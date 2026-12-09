from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from . import db, ratings, render
from .fulltext import fetch_fulltext
from .llm import opencode_binary
from .score import compute_novelty, score_papers, select
from .sources import _client, fetch_arxiv, fetch_openalex, fetch_rss, normalize_openalex
from .summarize import summarize_all, summarize_deep, summarize_headlines
from .util import (
    HOME,
    LOG_DIR,
    ROOT,
    authors_config,
    date_range_days,
    ensure_home,
    journals_config,
    log,
    now_iso,
    profile_text,
    read_time_words,
    settings,
    setup_logging,
    title_sig,
    today,
    topics_config,
)

PLIST_LABEL = "com.litdrip.daily"


# ---------------------------------------------------------------- fetching


def journal_map() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for journal in journals_config()["journals"]:
        for issn in journal.get("issn") or []:
            out[str(issn)] = journal
    return out


def fetch_sources(conn, cfg) -> dict:
    start_day, end_day = date_range_days(int(cfg.get("window_days", 5)), today(cfg))
    start = date.fromisoformat(start_day)
    end = date.fromisoformat(end_day)
    journals = journals_config()["journals"]
    authors = authors_config()["authors"]
    topics = topics_config()

    issns = [str(i) for j in journals for i in (j.get("issn") or [])]
    author_ids = [a["openalex_id"] for a in authors if a.get("openalex_id")]
    searches: list[str] = []
    for topic in topics["topics"]:
        searches.extend(topic.get("openalex") or [])
    arxiv_queries: list[str] = []
    for topic in topics["topics"]:
        arxiv_queries.extend(topic.get("arxiv") or [])

    counts = {"raw": 0, "new": 0, "openalex": 0, "arxiv": 0, "rss": 0}
    seen_new: set[str] = set()

    def store(paper: dict) -> None:
        counts["raw"] += 1
        pid, is_new = db.upsert_paper(conn, paper)
        if is_new:
            counts["new"] += 1
            seen_new.add(pid)

    with _client(cfg) as client:
        items = fetch_openalex(client, cfg, issns, author_ids, searches, start_day)
        for item in items:
            paper = normalize_openalex(item, journal_map())
            if not paper or not paper.get("published"):
                continue
            if not (start_day <= paper["published"] <= end_day):
                continue
            store(paper)
            counts["openalex"] += 1

        arxiv_papers = fetch_arxiv(client, cfg, arxiv_queries, start, end)
        # author queries: surname search is noisy, so keep only real surname hits
        for author in authors:
            query = author.get("arxiv")
            if not query:
                continue
            surname = (author.get("name") or "").split()[-1].lower()
            for paper in fetch_arxiv(client, cfg, [query], start, end):
                names = " ".join(paper.get("authors") or []).lower()
                if surname and surname in names:
                    arxiv_papers.append(paper)
        for paper in arxiv_papers:
            store(paper)
            counts["arxiv"] += 1

        feeds = [j for j in journals if j.get("rss")]
        for paper in fetch_rss(client, cfg, feeds, start, end):
            store(paper)
            counts["rss"] += 1

    log.info("fetched %(raw)s raw, %(new)s new", counts)
    return counts


# ---------------------------------------------------------------- scoring


def score_candidates(conn, cfg) -> list[dict]:
    start_day, end_day = date_range_days(int(cfg.get("window_days", 5)), today(cfg))
    topics = topics_config()
    authors = authors_config()["authors"]
    rows = conn.execute(
        """SELECT * FROM papers WHERE published >= ? AND published <= ? AND digest_date IS NULL
           ORDER BY published DESC LIMIT ?""",
        (start_day, end_day, int(cfg.get("hard_cap_candidates", 120))),
    ).fetchall()

    scored = score_papers(
        rows,
        topics["topics"],
        topics["stretch"],
        journals_config()["journals"],
        authors,
        db.topic_affinity(conn),
        db.author_affinity(conn),
        date.fromisoformat(end_day),
    )
    history = db.delivered(conn, since=(date.fromisoformat(end_day) - timedelta(days=400)).isoformat())
    novelty = compute_novelty(history, scored)
    values = sorted((v for v, _ in novelty.values()), reverse=True) if novelty else []
    cutoff = values[max(0, len(values) // 4 - 1)] if len(values) >= 8 else None
    for paper in scored:
        value, titles = novelty.get(paper["id"], (1.0, []))
        paper["novelty"] = value
        paper["novelty_titles"] = titles
        paper["new_to_you"] = bool(cutoff is not None and value >= cutoff)
        db.set_scoring(conn, paper["id"], paper["topic_ids"], paper["score"], value,
                       titles[0] if titles else "", paper["stray"], paper.get("best_topic") or "")
    log.info("scored %s candidates", len(scored))
    return scored


def build_context(conn, paper: dict, cfg, stretch: bool) -> dict:
    nearest_rows = []
    for title in (paper.get("novelty_titles") or [])[:3]:
        row = conn.execute(
            """SELECT p.title, p.published, r.relevance FROM papers p
               LEFT JOIN ratings r ON r.paper_id = p.id WHERE p.title = ? LIMIT 1""",
            (title,),
        ).fetchone()
        if row:
            nearest_rows.append(dict(row))

    author_rows = []
    if paper.get("matched_author_name"):
        surname = paper["matched_author_name"].split()[-1]
        rows = conn.execute(
            """SELECT p.title, p.published, r.relevance FROM papers p
               LEFT JOIN ratings r ON r.paper_id = p.id
               WHERE p.authors LIKE ? AND p.id != ? AND p.digest_date IS NOT NULL
               ORDER BY p.published DESC LIMIT 3""",
            (f"%{surname}%", paper["id"]),
        ).fetchall()
        author_rows = [dict(r) for r in rows]

    return {
        "profile": profile_text(),
        "nearest": nearest_rows,
        "author_rows": author_rows,
        "stretch": stretch,
    }


# ---------------------------------------------------------------- writing


def digest_roots(cfg) -> tuple[Path, Path]:
    out_root = HOME / str(cfg.get("out_dir") or "out")
    sync_root = Path(cfg["sync_dir"]) if cfg.get("sync_dir") else out_root
    return out_root, sync_root


def digest_subdir(cfg) -> str:
    return str(cfg.get("digest_subdir") or "digests").strip("/")


def digest_paths(cfg) -> tuple[Path, Path]:
    """Markdown archive: out_dir/<digest_subdir> and the same under sync_dir."""
    out_root, sync_root = digest_roots(cfg)
    out = out_root / digest_subdir(cfg)
    sync = sync_root / digest_subdir(cfg)
    out.mkdir(parents=True, exist_ok=True)
    sync.mkdir(parents=True, exist_ok=True)
    return out, sync


def html_for(cfg, conn, day, md_text: str, papers: list[dict]) -> str:
    payload = None
    try:
        from . import zotero

        if zotero.configured(cfg):
            payload = zotero.button_payload(conn, cfg, papers)
    except Exception as exc:
        log.warning("zotero buttons skipped: %s", exc)
    nav = '<a href="index.html">all digests</a>'
    return render.render_html(md_text, f"What to read — {day.isoformat()}", nav, zotero=payload)


def _write_text(path: Path, text: str, attempts: int = 5) -> bool:
    """Atomic write with retries: cloud file providers throw EDEADLK/EBUSY while syncing."""
    tmp = path.with_name(path.name + ".tmp")
    for attempt in range(attempts):
        try:
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
            return True
        except OSError as exc:
            if attempt == attempts - 1:
                log.warning("could not write %s: %s", path, exc)
                return False
            time.sleep(0.6 * (attempt + 1))
    return False


def _copy_file(src: Path, dst: Path, attempts: int = 5) -> bool:
    """Copy through a temp file and rename: cloud providers refuse to open some
    existing files directly (EDEADLK / "Need authenticator") but accept the rename."""
    data = src.read_bytes()
    tmp = dst.with_name(dst.name + ".litdrip-tmp")
    for attempt in range(attempts):
        try:
            tmp.write_bytes(data)
            os.replace(tmp, dst)
            return True
        except OSError as exc:
            if attempt == attempts - 1:
                log.warning("could not copy %s -> %s: %s", src.name, dst.parent, exc)
                try:
                    tmp.unlink()
                except OSError:
                    pass
                return False
            time.sleep(0.6 * (attempt + 1))
    return False


def _clear_conflict_copies(directory: Path, day: date) -> None:
    """Nextcloud duplicates a file instead of merging; keep the canonical one."""
    for path in directory.glob(f"{day.isoformat()}*"):
        if "conflicted copy" in path.name.lower():
            try:
                path.unlink()
                log.info("removed duplicate %s", path.name)
            except OSError:
                pass


def publish(cfg, day: date, md_text: str, html_text: str) -> tuple[Path, Path]:
    """Markdown into the archive subfolder, HTML and the index at the top level."""
    md_out, md_sync = digest_paths(cfg)
    out_root, sync_root = digest_roots(cfg)
    name = f"{day.isoformat()}.md"
    html_name = f"{day.isoformat()}.html"

    _write_text(md_out / name, md_text)
    _write_text(out_root / html_name, html_text)
    synced_ok = True
    if md_sync != md_out:
        synced_ok &= _copy_file(md_out / name, md_sync / name)
    if sync_root != out_root:
        synced_ok &= _copy_file(out_root / html_name, sync_root / html_name)
    if not synced_ok:
        log.warning("digest written locally but the synced copy is incomplete: %s", sync_root)

    for directory in {md_sync, md_out, sync_root, out_root}:
        _clear_conflict_copies(directory, day)
        # an older layout left the html next to the markdown; keep one copy
        stray = directory / html_name
        if directory in (md_sync, md_out) and stray.exists():
            stray.unlink()

    write_index(cfg, md_out, md_sync)
    return md_out / name, md_sync / name


def write_index(cfg, out: Path, sync: Path) -> None:
    entries = []
    for path in sorted(out.glob("*.md"), reverse=True)[:60]:
        if path.name.startswith("expanded") or "conflicted copy" in path.name.lower():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        title_match = re.search(r"^#\s+(.+)$", text, re.M)
        counts_match = re.search(r"^`([^`]+)`", text, re.M)
        entries.append({
            "day": path.stem,
            "file": path.with_suffix(".html").name,
            "title": title_match.group(1).strip() if title_match else path.stem,
            "counts": counts_match.group(1).split("·")[0].strip() if counts_match else "",
        })
    sub = f"{len(entries)} digests · newest first · readable HTML here, markdown in {digest_subdir(cfg)}/"
    html_text = render.render_index(entries, sub)
    out_root, sync_root = digest_roots(cfg)
    _write_text(out_root / "index.html", html_text)
    if sync_root != out_root:
        _copy_file(out_root / "index.html", sync_root / "index.html")


def build_day(conn, cfg, limit: int | None = None, summarize: bool = True) -> dict:
    day = today(cfg)
    start_day, _ = date_range_days(int(cfg.get("window_days", 5)), day)
    window_start = date.fromisoformat(start_day)

    scored = score_candidates(conn, cfg)
    if not scored:
        log.warning("no candidates in window; nothing to write")
        return {"deep": 0, "headline": 0, "stretch": 0, "total": 0}

    max_deep = limit or int(cfg.get("max_deep", 10))
    stretch_n = int(cfg.get("stretch_per_day", 1)) if day.weekday() in (cfg.get("stretch_days") or []) else 0

    cutoff = (day - timedelta(days=30)).isoformat()
    recent_sigs = {
        title_sig(row["title"])
        for row in conn.execute(
            "SELECT title FROM papers WHERE digest_date IS NOT NULL AND digest_date >= ? AND digest_date < ?",
            (cutoff, day.isoformat()),
        )
    }

    stretch_pool = [p for p in scored if p["stray"] and not p["matched_author"]]
    stretch_pool.sort(key=lambda p: 0.55 * (p.get("novelty") or 1.0) + 0.45 * p["score"], reverse=True)

    deep, headlines, stretch = select(
        scored,
        max_deep,
        int(cfg.get("max_headlines", 25)),
        bool(cfg.get("author_always_deep", True)),
        stretch_pool,
        stretch_n,
        int(cfg.get("max_news", 8)),
        float(cfg.get("min_deep_score", 1.15)),
        float(cfg.get("min_headline_score", 0.85)),
        recent_sigs,
    )

    deep.sort(key=lambda p: p["score"], reverse=True)
    for i, paper in enumerate(deep, 1):
        paper["rank"] = i

    fulltexts: dict[str, str] = {}
    sources: dict[str, str] = {}
    if summarize and cfg.get("fulltext", True):
        targets = deep + stretch
        with _client(cfg) as client:
            def pull(paper):
                text, kind = fetch_fulltext(paper, cfg, client)
                return paper["id"], text, kind

            with ThreadPoolExecutor(max_workers=4) as pool:
                for pid, text, kind in pool.map(pull, targets):
                    fulltexts[pid] = text
                    sources[pid] = kind

    summaries: dict[str, str] = {}
    headline_lines: dict[str, str] = {}
    if summarize:
        contexts = {p["id"]: build_context(conn, p, cfg, p["tier"] == "stretch") for p in deep + stretch}
        summaries = summarize_all(deep + stretch, contexts, fulltexts, cfg)
        headline_lines = summarize_headlines(headlines, cfg)

    for paper in headlines:
        line = headline_lines.get(paper["id"], "")
        if line:
            db.set_summary(conn, paper["id"], line, "headline", cfg.get("model"), 0)

    for paper in deep + stretch:
        paper["summary_source"] = sources.get(paper["id"], "abstract")
        if summarize:
            summary = summaries.get(paper["id"], "")
            if summary:
                db.set_summary(conn, paper["id"], summary, paper["summary_source"],
                               cfg.get("model"), read_time_words(summary))

    note = ""
    if not summarize:
        note = "Dry run — no summaries were generated. Re-run without --no-summarize for the real thing."

    md_text = render.render_markdown(
        day, deep, headlines, headline_lines, stretch, summaries, now_iso(cfg), window_start, note
    )
    out_dir, _ = digest_paths(cfg)
    md_text = _apply_ticks(md_text, out_dir / f"{day.isoformat()}.md")
    html_text = html_for(cfg, conn, day, md_text, deep + stretch)

    for paper in deep:
        db.set_tier(conn, paper["id"], "deep", day.isoformat())
    for paper in stretch:
        db.set_tier(conn, paper["id"], "stretch", day.isoformat())
    for paper in headlines:
        db.set_tier(conn, paper["id"], "headline", day.isoformat())

    local, synced = publish(cfg, day, md_text, html_text)

    log.info("wrote %s (deep %s, stretch %s, headlines %s)", synced, len(deep), len(stretch), len(headlines))
    return {
        "deep": len(deep),
        "headline": len(headlines),
        "stretch": len(stretch),
        "total": len(scored),
        "path": str(synced),
    }


# ---------------------------------------------------------------- commands


def cmd_setup(args) -> int:
    from .wizard import run_setup

    return run_setup(args)


def cmd_fetch(args) -> int:
    cfg = settings()
    conn = db.connect()
    counts = fetch_sources(conn, cfg)
    print(f"fetched {counts['raw']} records, {counts['new']} new "
          f"(openalex {counts['openalex']}, arxiv {counts['arxiv']}, rss {counts['rss']})")
    return 0


def cmd_score(args) -> int:
    cfg = settings()
    conn = db.connect()
    scored = score_candidates(conn, cfg)
    for paper in scored[: args.limit or 15]:
        print(f"{paper['score']:.2f}  nov {paper.get('novelty')}  "
              f"{paper.get('journal_short') or '':10.10s}  {paper['title'][:88]}")
    return 0


def cmd_write(args) -> int:
    cfg = settings()
    conn = db.connect()
    result = build_day(conn, cfg, limit=args.limit, summarize=not args.no_summarize)
    if not result.get("total"):
        print("nothing in the window yet — fetching first, this takes a minute...")
        fetch_sources(conn, cfg)
        result = build_day(conn, cfg, limit=args.limit, summarize=not args.no_summarize)
    print(f"deep {result['deep']} · stretch {result['stretch']} · headlines {result['headline']}")
    if not result["deep"] and not result["headline"]:
        print("Nothing matched. Check the keywords with `litdrip score`, or widen them with "
              "`litdrip setup --add`.")
    if result.get("path"):
        print(result["path"])
    return 0


def _ticked_line(relevance: int | None, interest: int | None) -> str:
    def boxes(value):
        return "  ".join(f"[{'x' if value == i else ' '}]{i}" for i in range(1, 6))

    return f"Relevance  {boxes(relevance)}     Interest  {boxes(interest)}"


def _apply_ticks(md_text: str, path: Path) -> str:
    """Carry ticked boxes over when a digest is re-rendered."""
    if not path.exists():
        return md_text
    try:
        ticks = ratings.parse_file(path)
    except Exception:
        return md_text
    for pid, relevance, interest in ticks:
        if not relevance and not interest:
            continue
        marker = f"<!-- litdrip:{pid} -->"
        start = md_text.find(marker)
        if start < 0:
            continue
        end = md_text.find("<!-- litdrip:", start + len(marker))
        block = md_text[start:end if end > 0 else len(md_text)]
        block = re.sub(r"(?m)^Relevance .*$", _ticked_line(relevance, interest), block, count=1)
        md_text = md_text[:start] + block + (md_text[end:] if end > 0 else "")
    return md_text


def _day_papers(conn, day):
    rows = conn.execute(
        "SELECT * FROM papers WHERE digest_date = ? AND tier IS NOT NULL ORDER BY score DESC",
        (day.isoformat(),),
    ).fetchall()
    papers = []
    for row in rows:
        paper = dict(row)
        paper["authors_list"] = json.loads(paper["authors"] or "[]")
        papers.append(paper)
    return papers


def rebuild(conn, cfg, day: date) -> Path | None:
    """Re-render a stored day from the database, keeping whatever ticks exist."""
    papers = _day_papers(conn, day)
    if not papers:
        return None
    deep = [p for p in papers if p["tier"] == "deep"]
    stretch = [p for p in papers if p["tier"] == "stretch"]
    headlines = [p for p in papers if p["tier"] == "headline"]
    summaries = {p["id"]: p.get("summary") or "" for p in deep + stretch}
    headline_lines = {p["id"]: p.get("summary") or "" for p in headlines}

    md_text = render.render_markdown(
        day, deep, headlines, headline_lines, stretch, summaries, now_iso(cfg),
        day - timedelta(days=int(cfg.get("window_days", 5))), "",
    )
    out, _ = digest_paths(cfg)
    md_text = _apply_ticks(md_text, out / f"{day.isoformat()}.md")
    html_text = html_for(cfg, conn, day, md_text, deep + stretch)
    local, _synced = publish(cfg, day, md_text, html_text)
    print(f"deep {len(deep)} · stretch {len(stretch)} · headlines {len(headlines)} -> {local}")
    return local


def cmd_render(args) -> int:
    cfg = settings()
    conn = db.connect()
    day = date.fromisoformat(args.date) if args.date else today(cfg)
    if rebuild(conn, cfg, day) is None:
        print(f"nothing delivered on {day.isoformat()}")
        return 1
    return 0


def cmd_resummarize(args) -> int:
    """Rewrite the day's write-ups with the current prompt, then rebuild."""
    cfg = settings()
    conn = db.connect()
    day = date.fromisoformat(args.date) if args.date else today(cfg)
    papers = [p for p in _day_papers(conn, day) if p["tier"] in ("deep", "stretch")]
    if not papers:
        print(f"nothing to re-summarise on {day.isoformat()}")
        return 1

    fulltexts: dict[str, str] = {}
    sources: dict[str, str] = {}
    if cfg.get("fulltext", True):
        with _client(cfg) as client:
            def pull(paper):
                return (paper["id"], *fetch_fulltext(paper, cfg, client))

            with ThreadPoolExecutor(max_workers=4) as pool:
                for pid, text, kind in pool.map(pull, papers):
                    fulltexts[pid] = text
                    sources[pid] = kind

    contexts = {p["id"]: build_context(conn, p, cfg, p["tier"] == "stretch") for p in papers}
    summaries = summarize_all(papers, contexts, fulltexts, cfg)
    for paper in papers:
        summary = summaries.get(paper["id"], "")
        if summary:
            kind = sources.get(paper["id"], "abstract")
            db.set_summary(conn, paper["id"], summary, kind, cfg.get("model"), read_time_words(summary))
    rebuild(conn, cfg, day)
    return 0


def cmd_rate(args) -> int:
    cfg = settings()
    conn = db.connect()
    out_root, sync_root = digest_roots(cfg)
    stats = ratings.ingest(conn, [sync_root, out_root])
    print(f"{stats['rated']} ratings across {stats['papers']} papers ({stats['updated']} changed)")
    return 0


def cmd_run(args) -> int:
    cfg = settings()
    conn = db.connect()
    started = now_iso(cfg)
    out_root, sync_root = digest_roots(cfg)
    stats = ratings.ingest(conn, [sync_root, out_root])
    if stats["updated"]:
        log.info("ingested %s ratings", stats["updated"])
    try:
        from . import zotero

        if zotero.configured(cfg):
            pushed = zotero.push_rated(conn, cfg)
            if pushed.get("pushed"):
                log.info("pushed %s papers to Zotero", pushed["pushed"])
    except Exception as exc:
        log.warning("zotero step skipped: %s", exc)

    counts = fetch_sources(conn, cfg)
    result = build_day(conn, cfg, summarize=not args.no_summarize)
    db.log_run(
        conn, started, bool(result.get("deep")), counts["raw"], counts["new"],
        result.get("deep", 0), result.get("headline", 0), result.get("stretch", 0),
        cfg.get("model"), "" if result.get("deep") else "nothing selected",
    )
    print(f"{result.get('deep', 0)} deep, {result.get('headline', 0)} headlines, "
          f"{result.get('stretch', 0)} stretch -> {result.get('path', 'nothing')}")
    return 0


def cmd_stats(args) -> int:
    conn = db.connect()
    papers = conn.execute("SELECT COUNT(*) c FROM papers").fetchone()["c"]
    delivered = conn.execute(
        "SELECT COUNT(*) c FROM papers WHERE digest_date IS NOT NULL"
    ).fetchone()["c"]
    rated = conn.execute(
        """SELECT COUNT(*) c, AVG(ratings.relevance) r, AVG(ratings.interest) i
           FROM ratings WHERE relevance IS NOT NULL"""
    ).fetchone()
    print(f"papers in db: {papers}   delivered: {delivered}   rated: {rated['c']}")
    if rated["c"]:
        print(f"mean relevance {rated['r']:.2f}/5   mean interest {rated['i']:.2f}/5")

    by_author = conn.execute(
        """SELECT p.authors, r.relevance FROM ratings r JOIN papers p ON p.id = r.paper_id
           WHERE r.relevance IS NOT NULL"""
    ).fetchall()
    import json
    from collections import defaultdict

    tally: dict[str, list[int]] = defaultdict(list)
    for row in by_author:
        for name in json.loads(row["authors"] or "[]"):
            tally[name].append(row["relevance"])
    ranked = sorted(
        ((n, v) for n, v in tally.items() if len(v) >= 2),
        key=lambda kv: (sum(kv[1]) / len(kv[1]), len(kv[1])),
        reverse=True,
    )
    for name, vals in ranked[:8]:
        print(f"  {sum(vals) / len(vals):.1f}/5  ({len(vals)} papers)  {name}")

    aff = db.topic_affinity(conn)
    if aff:
        print("topic affinity:", ", ".join(f"{k} {v:.2f}" for k, v in sorted(aff.items())))
    aff = db.author_affinity(conn)
    if aff:
        print("author affinity:", ", ".join(f"{k} {v:.2f}" for k, v in sorted(aff.items())))

    print("\nrecent runs:")
    for run in conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 6").fetchall():
        print(f"  {run['started'][:16]}  ok={run['ok']}  deep={run['n_deep']} "
              f"head={run['n_headline']}  new={run['n_new']}  {run['note'] or ''}")
    return 0


def cmd_zotero(args) -> int:
    from . import zotero

    cfg = settings()
    conn = db.connect()
    if not zotero.configured(cfg) and not args.dry_run:
        print("Zotero is not configured. Add a block like this to config/settings.local.yaml:\n\n"
              "zotero:\n"
              '  library_id: "1234567"   # zotero.org/settings/keys\n'
              "  library_type: user\n"
              '  api_key: "..."\n'
              '  collection: "Want to read from digest"\n'
              "  auto_add_min_relevance: 4\n"
              "  upload_pdf: false\n")
        return 1

    if args.check:
        zot = zotero.client(cfg)
        collections = zot.everything(zot.collections())
        print(f"zotero: connected to library {zot.library_id} ({len(collections)} collections)")
        key = zotero.collection_key(zot, conn, cfg)
        print(f"zotero: collection key {key}")
        try:
            for name, bucket_key in zotero.bucket_keys(zot, conn, cfg, key).items():
                print(f"  want to read / {name:24s} {bucket_key}")
        except Exception as exc:
            print(f"  subcollections unavailable: {str(exc)[:140]}")
        try:
            read_root, read_keys = zotero.read_tree(zot, conn, cfg)
            print(f"zotero: read collection {zotero.read_collection_name(cfg)} ({read_root})")
            for name, bucket_key in read_keys.items():
                print(f"  read / {name:31s} {bucket_key}")
        except Exception as exc:
            print(f"  read subtree unavailable: {str(exc)[:140]}")
        return 0

    if args.numbers:
        day = today(cfg)
        mapping, _path = _number_map(day, cfg)
        ids = [mapping[n] for n in args.numbers if n in mapping]
        missing = [n for n in args.numbers if n not in mapping]
        if missing:
            print(f"no such paper numbers in today's digest: {missing}")
        rows = [dict(r) for r in conn.execute(
            f"SELECT * FROM papers WHERE id IN ({','.join('?' * len(ids))})", ids)] if ids else []
        stats = zotero.push_papers(conn, cfg, rows, upload_pdf=bool(args.pdf), dry_run=args.dry_run)
    else:
        if args.dry_run:
            block = cfg.get("zotero") or {}
            threshold = int(block.get("auto_add_min_relevance") or 4)
            rows = conn.execute(
                """SELECT p.* FROM papers p JOIN ratings r ON r.paper_id = p.id
                   WHERE r.relevance >= ? AND p.zotero_key IS NULL""",
                (threshold,),
            ).fetchall()
            stats = zotero.push_papers(conn, cfg, [dict(r) for r in rows], dry_run=True)
        else:
            stats = zotero.push_rated(conn, cfg)

    print(f"pushed {stats['pushed']} · skipped {stats['skipped']} · failed {stats['failed']}"
          + ("  (dry run, nothing sent)" if stats.get("dry_run") else ""))
    return 0 if not stats["failed"] else 1


def cmd_zotero_tidy(args) -> int:
    from . import zotero

    cfg = settings()
    conn = db.connect()
    if not zotero.configured(cfg):
        print("Zotero is not configured; run `litdrip zotero` to see the config block")
        return 1
    stats = zotero.tidy_collection(conn, cfg, dry_run=not args.apply, limit=args.limit)
    for bucket, title in stats["plan"]:
        print(f"{bucket:38s} {title}")
    if stats["duplicates"]:
        for title in stats["duplicates"]:
            print(f"{'duplicate':38s} {title[:88]}")
    print(f"{stats['total']} items · {stats['classified']} to file · {stats['skipped']} already filed · "
          f"{stats['failed']} failed · {len(stats['duplicates'])} duplicates")
    if not args.apply:
        print("dry run — add --apply to write the subcollections")
    return 0 if not stats["failed"] else 1


def cmd_watch_pdfs(args) -> int:
    from . import zotero

    cfg = settings()
    conn = db.connect()
    if not zotero.configured(cfg):
        print("Zotero is not configured; see `litdrip zotero` for the config block")
        return 1
    stats = zotero.scan_downloads(conn, cfg, dry_run=args.dry_run)
    print(f"{stats['found']} new pdfs · {stats['matched']} matched a digest paper · "
          f"{stats['pushed']} pushed · {stats['failed']} failed")
    return 0


def cmd_install_watcher(args) -> int:
    if sys.platform != "darwin":
        print("the downloads watcher is macOS only; on Windows call `litdrip watch-pdfs` from Task Scheduler")
        return 1
    agents = Path.home() / "Library" / "LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    plist_path = agents / "com.litdrip.watch.plist"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "Label": "com.litdrip.watch",
        "ProgramArguments": [str(_venv_python()), "-m", "litdrip", "watch-pdfs"],
        "WorkingDirectory": str(HOME),
        "WatchPaths": [str(Path.home() / "Downloads")],
        "ThrottleInterval": 60,
        "StandardOutPath": str(LOG_DIR / "watcher.out.log"),
        "StandardErrorPath": str(LOG_DIR / "watcher.err.log"),
        "RunAtLoad": False,
    }
    plist_path.write_bytes(plistlib.dumps(payload))
    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(plist_path)], capture_output=True)
    result = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"launchctl bootstrap failed: {result.stderr.strip()}")
        return 1
    print(f"watching {Path.home() / 'Downloads'} for new PDFs -> {plist_path}")
    return 0


def _number_map(day: date, cfg) -> tuple[dict[int, str], Path | None]:
    out, _ = digest_paths(cfg)
    path = out / f"{day.isoformat()}.md"
    if not path.exists():
        return {}, None
    text = path.read_text(encoding="utf-8")
    blocks = re.split(r"<!--\s*(?:wtrt|litdrip):(\S+?)\s*-->", text)
    mapping: dict[int, str] = {}
    for i in range(1, len(blocks) - 1, 2):
        pid, block = blocks[i], blocks[i + 1]
        match = re.search(r"^##\s+(\d+)\.", block, re.M) or re.search(r"^(\d+)\.\s", block, re.M)
        if match:
            mapping[int(match.group(1))] = pid
    return mapping, path


def cmd_rate_set(args) -> int:
    """Rate by digest number, e.g. litdrip rate-set 4:5:3 7:2:1  (number:relevance:interest)."""
    cfg = settings()
    conn = db.connect()
    day = date.fromisoformat(args.date) if args.date else today(cfg)
    mapping, path = _number_map(day, cfg)
    if not mapping:
        print(f"no digest for {day.isoformat()}")
        return 1
    saved = 0
    for token in args.ratings:
        parts = re.split(r"[:/]", token)
        if len(parts) < 2 or not parts[0].strip().isdigit():
            print(f"skip {token!r}: expected number:relevance:interest")
            continue
        number = int(parts[0])
        relevance = int(parts[1]) if parts[1].strip().isdigit() else None
        interest = int(parts[2]) if len(parts) > 2 and parts[2].strip().isdigit() else None
        pid = mapping.get(number)
        if not pid:
            print(f"skip {token!r}: no paper number {number}")
            continue
        if relevance and not 1 <= relevance <= 5 or interest and not 1 <= interest <= 5:
            print(f"skip {token!r}: scores are 1-5")
            continue
        db.upsert_rating(conn, pid, relevance, interest, "chat")
        saved += 1
        print(f"{number}: relevance {relevance or '-'}, interest {interest or '-'}")
    print(f"{saved} ratings saved")
    return 0 if saved else 1


def cmd_expand(args) -> int:
    cfg = settings()
    conn = db.connect()
    out, sync = digest_paths(cfg)
    digests = sorted([p for p in out.glob("*.md") if not p.name.startswith("expanded")], reverse=True)
    if not digests:
        print("no digest to expand yet")
        return 1
    text = digests[0].read_text(encoding="utf-8")
    number_to_id: dict[int, str] = {}
    blocks = re.split(r"<!--\s*(?:wtrt|litdrip):(\S+?)\s*-->", text)
    for i in range(1, len(blocks) - 1, 2):
        pid, block = blocks[i], blocks[i + 1]
        match = re.search(r"^##\s+(\d+)\.", block, re.M) or re.search(r"^(\d+)\.\s", block, re.M)
        if match:
            number_to_id[int(match.group(1))] = pid

    wanted = []
    for raw in args.numbers.replace(",", " ").split():
        if raw.isdigit() and int(raw) in number_to_id:
            wanted.append(number_to_id[int(raw)])
        elif raw.startswith(("doi:", "arxiv:", "openalex:")):
            wanted.append(raw)
    if not wanted:
        print("could not map those numbers; run `litdrip list` to see the digest numbering")
        return 1

    sections = [f"# Expanded — {today(cfg).isoformat()}", "",
                f"From the {digests[0].stem} digest, written up properly.", ""]
    for pid in wanted:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
        if not row:
            continue
        paper = dict(row)
        paper["authors_list"] = json.loads(paper["authors"] or "[]")
        with _client(cfg) as client:
            fulltext, kind = fetch_fulltext(paper, cfg, client)
        ctx = build_context(conn, paper, cfg, False)
        if len(paper.get("abstract") or "") < 150 and not fulltext:
            summary = ("**Gist**\n\n- No abstract or full text is available for this record, so it was not summarised.\n\n"
                       "**What they did**\n\nOpen the DOI to read the paper itself.\n\n"
                       "**Why it matters for me**\n\nUnknown until it can be read.")
        else:
            summary = summarize_deep(paper, ctx, cfg, fulltext)
        paper["summary_source"] = kind
        paper["tier"] = "deep"
        section = render._deep_block(1, paper, summary)
        section = re.sub(r"^## 1\..*$", lambda _m: f"## {paper['title']}", section, count=1, flags=re.M)
        sections.append(section)
        db.set_summary(conn, pid, summary, kind, cfg.get("model"), read_time_words(summary))
        db.set_tier(conn, pid, "deep", digests[0].stem)

    path = out / f"expanded-{today(cfg).isoformat()}.md"
    path.write_text("\n".join(sections), encoding="utf-8")
    if sync != out:
        shutil.copy2(path, sync / path.name)
    print(path)
    return 0


def cmd_doctor(args) -> int:
    cfg = settings()
    ok = True
    binary = opencode_binary()
    print(f"opencode:  {binary or 'NOT FOUND'}")
    ok = ok and bool(binary)

    try:
        conn = db.connect()
        print(f"database:  {db.db_path()} ({conn.execute('SELECT COUNT(*) c FROM papers').fetchone()['c']} papers)")
    except Exception as exc:
        print(f"database:  FAILED {exc}")
        ok = False

    key = cfg.get("openalex_api_key") or os.environ.get("OPENALEX_API_KEY")
    print(f"openalex:  key {'set' if key else 'MISSING (works, but on the shared free budget)'}")
    try:
        import httpx

        r = httpx.get("https://api.openalex.org/works", params={"per-page": 1}, timeout=20)
        print(f"openalex:  reachable ({r.status_code})")
    except Exception as exc:
        print(f"openalex:  unreachable: {exc}")
        ok = False

    out_root, sync_root = digest_roots(cfg)
    md_out, md_sync = digest_paths(cfg)
    writable = os.access(sync_root, os.W_OK)
    print(f"output:    {out_root}  (markdown in {digest_subdir(cfg)}/)")
    print(f"sync:      {sync_root}{'' if writable else '  NOT WRITABLE'}")
    print(f"markdown:  {md_out}")
    ok = ok and writable

    j = journals_config()["journals"]
    a = authors_config()["authors"]
    t = topics_config()
    print(f"config:    {len(j)} journals, {len(a)} authors, {len(t['topics'])} topics, "
          f"{len(t['stretch'])} stretch")

    from .llm import provider_name

    print(f"provider:  {provider_name(cfg)} · model {cfg.get('model')}")

    if args.llm:
        from .llm import run_llm

        try:
            reply = run_llm("Reply with exactly: PONG", cfg.get("model"), cfg.get("model_fallback"), 120)
            print(f"model:     {cfg.get('model')} -> {reply.strip()[:40]!r}")
        except Exception as exc:
            print(f"model:     FAILED {exc}")
            ok = False
    print("\nOK" if ok else "\nproblems found")
    return 0 if ok else 1


def _venv_python() -> Path:
    if os.name == "nt":
        return ROOT / ".venv" / "Scripts" / "python.exe"
    return ROOT / ".venv" / "bin" / "python"


def _install_windows(args) -> int:
    bat = ROOT / "run-digest.bat"
    bat.write_text(
        "@echo off\r\n"
        f'cd /d "{ROOT}"\r\n'
        f'"{_venv_python()}" -m litdrip run >> "{LOG_DIR / "scheduler.log"}" 2>&1\r\n',
        encoding="utf-8",
    )
    task = "litdrip-digest"
    cmd = [
        "schtasks", "/Create", "/F", "/SC", "DAILY",
        "/ST", f"{args.hour:02d}:{args.minute:02d}",
        "/TN", task, "/TR", str(bat),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"schtasks failed: {result.stderr.strip() or result.stdout.strip()}")
        print(f"you can add {bat} to Task Scheduler by hand")
        return 1
    print(f"scheduled task '{task}' daily at {args.hour:02d}:{args.minute:02d} -> {bat}")
    return 0


def cmd_install_scheduler(args) -> int:
    if os.name == "nt":
        return _install_windows(args)
    if sys.platform != "darwin":
        script = _venv_python()
        print("add this to crontab -e:")
        print(f"  {args.minute} {args.hour} * * * cd {ROOT} && {script} -m litdrip run")
        return 0
    return cmd_install_launchd(args)


def cmd_uninstall_scheduler(args) -> int:
    if os.name == "nt":
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", "litdrip-digest"], capture_output=True)
        print("removed")
        return 0
    return cmd_uninstall_launchd(args)


def cmd_install_launchd(args) -> int:
    agents = Path.home() / "Library" / "LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    plist_path = agents / f"{PLIST_LABEL}.plist"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    python = Path(sys.executable)
    payload = {
        "Label": PLIST_LABEL,
        "ProgramArguments": [str(python), "-m", "litdrip", "run"],
        "WorkingDirectory": str(HOME),
        "EnvironmentVariables": {
            "PATH": f"{Path.home()}/.opencode/bin:{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/bin:/bin",
        },
        "StartCalendarInterval": {"Hour": args.hour, "Minute": args.minute},
        "StandardOutPath": str(LOG_DIR / "launchd.out.log"),
        "StandardErrorPath": str(LOG_DIR / "launchd.err.log"),
        "RunAtLoad": False,
        "ProcessType": "Background",
    }
    plist_path.write_bytes(plistlib.dumps(payload))
    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(plist_path)], capture_output=True)
    result = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"launchctl bootstrap failed: {result.stderr.strip()}")
        return 1
    print(f"installed {plist_path} — daily at {args.hour:02d}:{args.minute:02d}")
    return 0


def cmd_uninstall_launchd(args) -> int:
    plist_path = Path.home() / "Library" / "LaunchAgents" / f"{PLIST_LABEL}.plist"
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(plist_path)], capture_output=True)
    if plist_path.exists():
        plist_path.unlink()
    print("removed")
    return 0


def cmd_list(args) -> int:
    cfg = settings()
    out, _ = digest_paths(cfg)
    digests = sorted([p for p in out.glob("*.md") if not p.name.startswith("expanded")], reverse=True)
    if not digests:
        print("no digests yet")
        return 1
    text = digests[0].read_text(encoding="utf-8")
    blocks = re.split(r"<!--\s*(?:wtrt|litdrip):(\S+?)\s*-->", text)
    for i in range(1, len(blocks) - 1, 2):
        block = blocks[i + 1]
        match = re.search(r"^##\s+(\d+)\.\s+(.+)$", block, re.M)
        if match:
            print(f"{match.group(1):>3}  {match.group(2)[:96]}")
            continue
        match = re.search(r"^(\d+)\.\s+\*\*(.+?)\*\*", block, re.M)
        if match:
            print(f"{match.group(1):>3}  {match.group(2)[:96]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="litdrip", description="What To Read Today")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("setup", help="guided first-run configuration")
    p.add_argument("--answers", default=None, help="YAML file with the answers, for scripted setup")
    p.add_argument("--force", action="store_true", help="replace an existing config without asking")
    p.add_argument("--add", action="store_true", help="add authors, journals or keywords to the existing config")
    p.add_argument("--skip-preview", action="store_true", help="do not fetch a preview")
    p.set_defaults(func=cmd_setup)

    p = sub.add_parser("fetch", help="pull new papers from OpenAlex, arXiv and RSS")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("score", help="score and rank whatever is in the window")
    p.add_argument("--limit", type=int, default=15)
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("write", help="build the digest")
    p.add_argument("--limit", type=int, default=None, help="override max_deep")
    p.add_argument("--no-summarize", action="store_true", help="skip the LLM, dry run")
    p.set_defaults(func=cmd_write)

    p = sub.add_parser("render", help="rebuild the digest from the database (no LLM)")
    p.add_argument("--date", default=None, help="YYYY-MM-DD, default today")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("resummarize", help="rewrite the day's write-ups with the current prompt")
    p.add_argument("--date", default=None, help="YYYY-MM-DD, default today")
    p.set_defaults(func=cmd_resummarize)

    p = sub.add_parser("rate", help="read ticked ratings out of the digests")
    p.set_defaults(func=cmd_rate)

    p = sub.add_parser("run", help="full daily run")
    p.add_argument("--no-summarize", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("stats", help="what the data says about your taste")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("list", help="numbering of the latest digest")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("zotero", help="send rated papers to your Zotero library")
    p.add_argument("numbers", nargs="*", type=int, help="digest numbers; empty means everything rated 4+")
    p.add_argument("--dry-run", action="store_true", help="show what would be sent")
    p.add_argument("--check", action="store_true", help="test the credentials and collection")
    p.add_argument("--pdf", action="store_true", help="also download and attach the open-access PDF")
    p.set_defaults(func=cmd_zotero)

    p = sub.add_parser("zotero-tidy", help="sort the Zotero collection into broad subcollections")
    p.add_argument("--apply", action="store_true", help="write the changes (default is a dry run)")
    p.add_argument("--limit", type=int, default=300)
    p.set_defaults(func=cmd_zotero_tidy)

    p = sub.add_parser("watch-pdfs", help="match new PDFs in Downloads against the digest")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_watch_pdfs)

    p = sub.add_parser("install-watcher", help="run watch-pdfs whenever Downloads changes (macOS)")
    p.set_defaults(func=cmd_install_watcher)

    p = sub.add_parser("rate-set", help="rate by digest number (number:relevance:interest)")
    p.add_argument("ratings", nargs="+", help="e.g. 4:5:3 7:2:1")
    p.add_argument("--date", default=None)
    p.set_defaults(func=cmd_rate_set)

    p = sub.add_parser("expand", help="write up papers you asked for")
    p.add_argument("numbers", help="numbers from the digest, e.g. '12,17'")
    p.set_defaults(func=cmd_expand)

    p = sub.add_parser("doctor", help="check the plumbing")
    p.add_argument("--llm", action="store_true", help="also test the summariser model")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("install-scheduler", aliases=["install-launchd"],
                       help="run automatically every morning (launchd or Task Scheduler)")
    p.add_argument("--hour", type=int, default=6)
    p.add_argument("--minute", type=int, default=30)
    p.set_defaults(func=cmd_install_scheduler)

    p = sub.add_parser("uninstall-scheduler", aliases=["uninstall-launchd"],
                       help="stop running automatically")
    p.set_defaults(func=cmd_uninstall_scheduler)

    args = parser.parse_args(argv)
    setup_logging(args.verbose)
    ensure_home()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())

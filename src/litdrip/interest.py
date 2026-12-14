"""Interest signal taken from the Zotero library instead of ticked boxes.

Nobody reliably ticks two boxes per paper, so the library is the rating: a paper
you saved into `00_want to read` is one you cared about, and one filed under
`01_read` is one you actually read. Leaving a paper alone is deliberately not a
dislike — there is no negative evidence here. That is why saves feed a *share*
model (how often a topic earns a save) rather than a 1-5 mean.

Only those two trees are read. Everything else in the library is ignored on
purpose, and the table mirrors the scope: move an item out and it stops counting
at the next sync.

No agent or schedule is needed. This is plain API plus arithmetic, refreshed at
the start of every daily run; editors who want to retune weights can read
`litdrip interest` themselves.
"""

from __future__ import annotations

from collections import Counter

from . import db
from .util import from_json, title_sig

SKIP_TYPES = {"attachment", "note", "annotation"}
READ_BONUS = 1.5
PRIOR = 4.0          # pseudo-count pulling a thin topic towards the baseline
MIN_DELIVERED = 6    # below this a per-topic rate is noise
CAPS = (0.85, 1.2)


def _block(cfg) -> dict:
    block = cfg.get("zotero") or {}
    return block if isinstance(block, dict) else {}


def enabled(cfg) -> bool:
    from . import zotero

    return bool(zotero.configured(cfg)) and bool(cfg.get("interest_from_zotero", True))


# ------------------------------------------------------------------ pulling


def _tree(zot) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for entry in zot.everything(zot.collections()):
        data = entry.get("data") or {}
        if data.get("deleted"):
            continue
        out[entry["key"]] = {
            "name": data.get("name") or "",
            "parent": data.get("parentCollection") or None,
        }
    return out


def _descendants(tree: dict[str, dict], roots: list[str]) -> set[str]:
    found = set(roots)
    changed = True
    while changed:
        changed = False
        for key, node in tree.items():
            if key not in found and node["parent"] in found:
                found.add(key)
                changed = True
    return found


def _roots_named(tree: dict[str, dict], names: list[str]) -> list[str]:
    wanted = {n for n in names if n}
    return [k for k, v in tree.items() if v["name"] in wanted and not v["parent"]]


def read_roots(tree: dict[str, dict], cfg) -> list[str]:
    name = str(_block(cfg).get("read_collection") or "01_read")
    return _roots_named(tree, [name])


def scope_roots(tree: dict[str, dict], cfg) -> list[str]:
    """Only `00_want to read` and `01_read` count; every other folder is ignored."""
    block = _block(cfg)
    names = [str(block.get("collection") or "00_want to read"),
             str(block.get("read_collection") or "01_read")]
    return _roots_named(tree, names)


def pull(cfg) -> list[dict]:
    """Library items inside the want-to-read and read trees, nothing else."""
    from . import zotero

    zot = zotero.client(cfg)
    tree = _tree(zot)
    scoped = _descendants(tree, scope_roots(tree, cfg))
    read = _descendants(tree, read_roots(tree, cfg))
    items: list[dict] = []
    for entry in zot.everything(zot.items(limit=100)):
        data = entry.get("data") or {}
        if data.get("deleted") or data.get("parentItem"):
            continue
        if (data.get("itemType") or "") in SKIP_TYPES:
            continue
        keys = [k for k in (data.get("collections") or []) if k in scoped]
        if not keys:
            continue
        creators = []
        for person in data.get("creators") or []:
            name = person.get("name") or " ".join(
                part for part in (person.get("firstName"), person.get("lastName")) if part
            )
            if name:
                creators.append(name.strip())
        items.append({
            "item_key": entry["key"],
            "doi": (data.get("DOI") or "").strip().lower() or None,
            "title": data.get("title") or "",
            "item_type": data.get("itemType") or "",
            "collection_keys": keys,
            "collections": [tree[k]["name"] for k in keys],
            "creators": creators,
            "is_read": any(k in read for k in keys),
            "date_added": (data.get("dateAdded") or "")[:10],
        })
    return items


# ----------------------------------------------------------------- matching


def _indexes(conn) -> tuple[dict[str, str], dict[str, str]]:
    by_doi: dict[str, str] = {}
    by_sig: dict[str, str] = {}
    for row in conn.execute("SELECT id, doi, title FROM papers"):
        if row["doi"]:
            by_doi.setdefault(row["doi"].lower(), row["id"])
        sig = title_sig(row["title"] or "")
        if sig:
            by_sig.setdefault(sig, row["id"])
    return by_doi, by_sig


def match(conn, item: dict, by_doi: dict[str, str], by_sig: dict[str, str]) -> str | None:
    if item.get("doi") and item["doi"] in by_doi:
        return by_doi[item["doi"]]
    sig = title_sig(item.get("title") or "")
    return by_sig.get(sig) if sig else None


def sync(conn, cfg) -> dict:
    """Pull the scoped library, remember it, and link each item to a digest paper."""
    items = pull(cfg)
    if not items:
        return {"items": 0, "matched": 0, "unmatched": 0, "read": 0, "dropped": 0}
    stamp = db.utc_now()
    by_doi, by_sig = _indexes(conn)
    matched = 0
    for item in items:
        item["paper_id"] = match(conn, item, by_doi, by_sig)
        db.upsert_save(conn, item, seen_at=stamp)
        if item["paper_id"]:
            matched += 1
    stale = conn.execute(
        "SELECT COUNT(*) c FROM saves WHERE seen_at IS NOT ?", (stamp,)
    ).fetchone()["c"]
    conn.execute("DELETE FROM saves WHERE seen_at IS NOT ?", (stamp,))
    conn.commit()
    # keep papers.zotero_key in step, so tomorrow's run does not push duplicates
    for item in items:
        if item["paper_id"]:
            conn.execute(
                "UPDATE papers SET zotero_key = COALESCE(zotero_key, ?) WHERE id = ?",
                (item["item_key"], item["paper_id"]),
            )
    conn.commit()
    return {
        "items": len(items),
        "matched": matched,
        "unmatched": len(items) - matched,
        "read": sum(1 for i in items if i["is_read"]),
        "dropped": stale,
    }


# ---------------------------------------------------------------- affinity


def _delivered(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, best_topic, authors FROM papers WHERE digest_date IS NOT NULL"
    )]


def _saved_delivered(conn) -> dict[str, float]:
    """paper_id -> weight. Read implies saved, and counts more."""
    out: dict[str, float] = {}
    for row in conn.execute(
        "SELECT paper_id, is_read FROM saves WHERE paper_id IS NOT NULL"
    ):
        weight = READ_BONUS if row["is_read"] else 1.0
        out[row["paper_id"]] = max(out.get(row["paper_id"], 0.0), weight)
    return out


def affinity(conn, cfg, strength: float | None = None) -> dict[str, float]:
    """Multiplier per topic from how often that topic earns a save.

    Attribution is by each paper's primary topic, not every tag it carries:
    otherwise a saved LLM-in-hydrology paper credits general LLM news as well
    and the one signal you care about gets diluted.

    Topics saved far more often than average gain a little weight; topics that
    never survive the cut lose a little. A prior keeps a thin week from swinging
    the ranking, and the caps keep one good week from taking over the digest.
    """
    delivered = _delivered(conn)
    saved = _saved_delivered(conn)
    if not delivered or not saved:
        return {}
    total = len(delivered)
    hits = sum(1 for p in delivered if p["id"] in saved)
    baseline = hits / total
    if baseline <= 0:
        return {}
    strength = float(strength if strength is not None else cfg.get("save_affinity_strength", 0.6))

    deliv: Counter = Counter()
    got: Counter = Counter()
    for paper in delivered:
        topic = paper["best_topic"]
        if not topic:
            continue
        deliv[topic] += 1
        got[topic] += saved.get(paper["id"], 0.0)
    out: dict[str, float] = {}
    for topic, n in deliv.items():
        if n < MIN_DELIVERED:
            continue
        rate = (got[topic] + PRIOR * baseline) / (n + PRIOR)
        out[topic] = round(max(CAPS[0], min(CAPS[1], (rate / baseline) ** strength)), 3)
    return out


def merged_affinity(conn, cfg) -> dict[str, float]:
    return affinity(conn, cfg)


# ------------------------------------------------------------------ report


def _classify_titles(titles: list[str]) -> Counter:
    """Rough topic split for saves that never appeared in a digest."""
    out: Counter = Counter()
    if not titles:
        return out
    try:
        from .util import topics_config

        topics = topics_config()["topics"]
    except Exception:
        return out
    for title in titles:
        head = (title or "").lower()
        best, best_hits = "other", 0
        for topic in topics:
            hits = sum(1 for kw in topic.get("keywords", []) if kw.lower() in head)
            if hits > best_hits:
                best, best_hits = topic["id"], hits
        out[best] += 1
    return out


def report(conn, cfg, days: int = 7) -> dict:
    from datetime import date, timedelta

    since = (date.today() - timedelta(days=days)).isoformat()
    delivered = _delivered(conn)
    saved = _saved_delivered(conn)
    total = len(delivered)
    hits = sum(1 for p in delivered if p["id"] in saved)
    baseline = hits / total if total else 0.0

    deliv: Counter = Counter()
    got: Counter = Counter()
    for paper in delivered:
        topic = paper["best_topic"]
        if not topic:
            continue
        deliv[topic] += 1
        got[topic] += saved.get(paper["id"], 0.0)
    mult = affinity(conn, cfg)
    topics = []
    for topic, n in deliv.most_common():
        rate = got[topic] / n if n else 0.0
        topics.append({
            "topic": topic,
            "delivered": n,
            "saved": got[topic],
            "rate": rate,
            "lift": (rate / baseline) if baseline else 0.0,
            "mult": mult.get(topic),
        })

    rows = conn.execute(
        "SELECT item_key, title, paper_id, is_read, date_added FROM saves ORDER BY date_added DESC"
    ).fetchall()
    recent = [dict(r) for r in rows if (r["date_added"] or "") >= since]
    outside = [r["title"] for r in rows if not r["paper_id"]]

    author_saves: Counter = Counter()
    for row in conn.execute("SELECT creators FROM saves"):
        for name in from_json(row["creators"], []):
            author_saves[name] += 1
    from .util import authors_config

    followed = set()
    try:
        for author in authors_config()["authors"]:
            surname = (author.get("name") or "").split()[-1].lower()
            if surname:
                followed.add(surname)
    except Exception:
        followed = set()
    authors = [
        {"name": name, "saves": n,
         "followed": bool(name.split()) and name.split()[-1].lower() in followed}
        for name, n in sorted(author_saves.items(), key=lambda kv: kv[1], reverse=True)[:12]
    ]

    return {
        "days": days,
        "items": conn.execute("SELECT COUNT(*) c FROM saves").fetchone()["c"],
        "matched": sum(1 for r in rows if r["paper_id"]),
        "read": sum(1 for r in rows if r["is_read"]),
        "delivered": total,
        "saved_delivered": hits,
        "baseline": baseline,
        "topics": topics,
        "recent": recent,
        "outside": _classify_titles(outside),
        "authors": authors,
    }


def print_report(rep: dict) -> None:
    from .util import topics_config

    labels = {t["id"]: t.get("label") or t["id"] for t in topics_config()["topics"]}
    labels.update({t["id"]: t.get("label") or t["id"] for t in topics_config()["stretch"]})
    print(f"zotero saves: {rep['items']} items in the want-to-read and read folders "
          f"· {rep['matched']} from digests · {rep['read']} read")
    print(f"save rate: {rep['saved_delivered']}/{rep['delivered']} delivered papers "
          f"({rep['baseline'] * 100:.1f}%)")
    print("\ntopic                delivered  saved   rate    lift  weight")
    for row in rep["topics"]:
        mult = f"{row['mult']:.2f}" if row["mult"] else "--"
        print(f"  {labels.get(row['topic'], row['topic'])[:22]:22s} {row['delivered']:6d} "
              f"{row['saved']:6.1f} {row['rate'] * 100:5.1f}% {row['lift']:5.2f}x  {mult}")
    if rep["recent"]:
        print(f"\nsaved in the last {rep['days']} days ({len(rep['recent'])}):")
        for row in rep["recent"][:12]:
            mark = "read " if row["is_read"] else "     "
            tag = "digest" if row["paper_id"] else "other "
            print(f"  {row['date_added']}  {mark} {tag}  {(row['title'] or '')[:74]}")
    if rep["outside"]:
        print("\nsaves that never appeared in a digest, by rough topic:")
        for topic, n in rep["outside"].most_common(8):
            print(f"  {n:4d}  {labels.get(topic, topic)}")
    if rep["authors"]:
        print("\nmost saved authors in those folders:")
        for row in rep["authors"]:
            mark = " (followed)" if row["followed"] else ""
            print(f"  {row['saves']:4d}  {row['name']}{mark}")

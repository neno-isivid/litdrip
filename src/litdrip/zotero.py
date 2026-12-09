from __future__ import annotations

import re
from pathlib import Path

from . import db
from .util import DATA_DIR, from_json, log, norm_title, title_sig, topics_config

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
TAG_BASE = ["digest", "want to read"]
DEFAULT_BUCKETS = {
    "Hydrology modelling": ["hydro-modelling"],
    "AI & deep learning for hydrology": ["ai-hydro", "dl-hydro"],
    "LLMs & agents": ["llm-hydro", "llm-news"],
    "Interpretability": ["interp"],
    "Adjacent fields": ["extreme-stats", "causal", "geo-foundation", "uncertainty"],
}
DEFAULT_BUCKET = "Unsorted"


def _cfg_block(cfg) -> dict:
    block = cfg.get("zotero") or {}
    return block if isinstance(block, dict) else {}


def configured(cfg) -> bool:
    block = _cfg_block(cfg)
    return bool(block.get("api_key") and block.get("library_id"))


def client(cfg):
    import pyzotero

    block = _cfg_block(cfg)
    if not (block.get("api_key") and block.get("library_id")):
        raise RuntimeError("zotero.api_key and zotero.library_id are not set in config/settings.local.yaml")
    factory = getattr(pyzotero, "Zotero", None) or getattr(pyzotero, "zotero")
    return factory(str(block["library_id"]), block.get("library_type", "user"), block["api_key"])


def _meta_get(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def _meta_set(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, value))
    conn.commit()


def _key_from(result) -> str | None:
    for bucket in ("successful", "success"):
        entries = result.get(bucket) if isinstance(result, dict) else None
        if isinstance(entries, dict):
            for value in entries.values():
                if isinstance(value, dict) and value.get("key"):
                    return value["key"]
    return None


def bucket_config(cfg) -> tuple[dict, str]:
    block = _cfg_block(cfg)
    buckets = block.get("buckets") or DEFAULT_BUCKETS
    names = {str(k): list(v) for k, v in buckets.items()}
    default = str(block.get("default_bucket") or DEFAULT_BUCKET)
    if default not in names:
        names[default] = []
    return names, default


def bucket_for_topics(topic_ids, cfg) -> str:
    buckets, default = bucket_config(cfg)
    for name, ids in buckets.items():
        if any(topic in ids for topic in topic_ids or []):
            return name
    return default


def classify_text(title: str, abstract: str, cfg) -> str:
    """Same keyword logic as the digest ranking, so categories stay predictable."""
    topics = topics_config()["topics"]
    head = (title or "").lower()
    body = (abstract or "").lower()
    best, best_score = "", 0
    for topic in topics:
        hits_t = sum(1 for kw in topic.get("keywords", []) if kw.lower() in head)
        hits_a = sum(1 for kw in topic.get("keywords", []) if kw.lower() in body)
        score = 3 * hits_t + hits_a
        if score > best_score:
            best, best_score = topic["id"], score
    if not best:
        return bucket_config(cfg)[1]
    return bucket_for_topics([best], cfg)


def _ensure_collection(zot, conn, name: str, parent_key: str | None, cache_key: str) -> str:
    cached = _meta_get(conn, cache_key)
    if cached:
        return cached
    # a rename in Zotero keeps the key, so look before creating
    try:
        for entry in zot.everything(zot.collections()):
            data = entry.get("data") or {}
            if data.get("deleted"):
                continue
            if data.get("name") == name and (data.get("parentCollection") or None) == parent_key:
                _meta_set(conn, cache_key, entry["key"])
                return entry["key"]
    except Exception as exc:
        log.debug("collection lookup failed: %s", exc)
    payload = {"name": name}
    if parent_key:
        payload["parentCollection"] = parent_key
    key = _key_from(zot.create_collections([payload]))
    if not key:
        raise RuntimeError(f"could not create Zotero collection {name!r}")
    _meta_set(conn, cache_key, key)
    return key


def bucket_keys(zot, conn, cfg, parent_key: str) -> dict[str, str]:
    buckets, _default = bucket_config(cfg)
    return {
        name: _ensure_collection(zot, conn, name, parent_key, f"zotero_bucket:{parent_key}:{name}")
        for name in buckets
    }


def read_collection_name(cfg) -> str:
    return str(_cfg_block(cfg).get("read_collection") or "01_read")


def read_tree(zot, conn, cfg) -> tuple[str, dict[str, str]]:
    """A parallel tree you move papers into once they are read."""
    name = read_collection_name(cfg)
    root = _ensure_collection(zot, conn, name, None, f"zotero_read_root:{name}")
    buckets, _default = bucket_config(cfg)
    keys = {
        bucket: _ensure_collection(zot, conn, bucket, root, f"zotero_read_bucket:{name}:{bucket}")
        for bucket in buckets
    }
    return root, keys


def collection_key(zot, conn, cfg) -> str:
    name = _cfg_block(cfg).get("collection") or "00_want to read"
    cached = _meta_get(conn, f"zotero_collection:{name}")
    if cached:
        return cached
    matches = []
    for col in zot.everything(zot.collections()):
        data = col.get("data") or {}
        if data.get("name") == name and not data.get("deleted") and not data.get("parentCollection"):
            matches.append(col["key"])
    if matches:
        if len(matches) > 1:
            log.warning("zotero: %s live collections named %r, using %s", len(matches), name, matches[0])
        _meta_set(conn, f"zotero_collection:{name}", matches[0])
        return matches[0]
    result = zot.create_collections([{"name": name}])
    key = None
    for bucket in ("successful", "success"):
        entries = result.get(bucket) if isinstance(result, dict) else None
        if isinstance(entries, dict):
            for value in entries.values():
                if isinstance(value, dict) and value.get("key"):
                    key = value["key"]
                    break
        if key:
            break
    if not key:
        raise RuntimeError(f"could not create Zotero collection {name!r}: {str(result)[:200]}")
    _meta_set(conn, f"zotero_collection:{name}", key)
    return key


def _split_name(name: str) -> dict:
    name = (name or "").strip()
    if not name:
        return {"creatorType": "author", "lastName": "Unknown"}
    parts = name.split()
    if len(parts) == 1:
        return {"creatorType": "author", "lastName": parts[0]}
    return {"creatorType": "author", "firstName": " ".join(parts[:-1]), "lastName": parts[-1]}


def tags_for(paper: dict, cfg) -> list[str]:
    """Short, stable tags: one primary topic, the venue, the year."""
    primary = paper.get("best_topic")
    if not primary:
        topics = from_json(paper.get("topic_ids"), [])
        primary = topics[0] if topics else ""
    tags = list(TAG_BASE) + list(_cfg_block(cfg).get("extra_tags") or [])
    if primary and primary != "llm-news":
        tags.append(primary)
    if paper.get("journal_short"):
        tags.append(str(paper["journal_short"]).lower())
    year = (paper.get("published") or "")[:4]
    if year.isdigit():
        tags.append(year)
    seen, out = set(), []
    for tag in tags:
        tag = re.sub(r"\s+", " ", tag).strip()
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


def build_item(zot, paper: dict, collections: list[str], cfg) -> dict:
    is_preprint = "arxiv" in (paper.get("sources") or "") or not paper.get("doi")
    item = zot.item_template("preprint" if is_preprint else "journalArticle")
    item["title"] = paper.get("title") or ""
    if is_preprint:
        item["repository"] = "arXiv" if paper.get("arxiv_id") else (paper.get("journal") or "")
        item["archiveID"] = f"arXiv:{paper['arxiv_id']}" if paper.get("arxiv_id") else ""
        item["url"] = paper.get("url") or ""
    else:
        item["publicationTitle"] = paper.get("journal") or ""
        item["DOI"] = paper.get("doi") or ""
        item["url"] = f"https://doi.org/{paper['doi']}" if paper.get("doi") else (paper.get("url") or "")
    item["date"] = paper.get("published") or ""
    item["abstractNote"] = paper.get("abstract") or ""
    item["creators"] = [_split_name(n) for n in from_json(paper.get("authors"), [])][:50]
    item["tags"] = [{"tag": t} for t in tags_for(paper, cfg)]
    item["collections"] = list(dict.fromkeys(collections))
    item["extra"] = f"Added by litdrip from the {(paper.get('digest_date') or '')} digest."
    return item


def item_payload(paper: dict, cfg, collections: list[str] | None = None) -> dict:
    """Plain Zotero API item, used both server-side and by the button in the HTML."""
    is_preprint = "arxiv" in (paper.get("sources") or "") or not paper.get("doi")
    item: dict = {
        "itemType": "preprint" if is_preprint else "journalArticle",
        "title": paper.get("title") or "",
        "creators": [_split_name(n) for n in from_json(paper.get("authors"), [])][:50],
        "date": paper.get("published") or "",
        "abstractNote": paper.get("abstract") or "",
        "tags": [{"tag": t} for t in tags_for(paper, cfg)],
        "extra": f"Added by litdrip from the {paper.get('digest_date') or ''} digest.",
    }
    if is_preprint:
        item["repository"] = "arXiv" if paper.get("arxiv_id") else (paper.get("journal") or "")
        item["archiveID"] = f"arXiv:{paper['arxiv_id']}" if paper.get("arxiv_id") else ""
        item["url"] = paper.get("url") or ""
    else:
        item["publicationTitle"] = paper.get("journal") or ""
        item["DOI"] = paper.get("doi") or ""
        item["url"] = f"https://doi.org/{paper['doi']}" if paper.get("doi") else (paper.get("url") or "")
    if collections:
        item["collections"] = list(dict.fromkeys(collections))
    return item


def button_payload(conn, cfg, papers: list[dict]) -> dict | None:
    """Everything the in-page button needs. Includes the API key, so only enable it
    when the digest stays somewhere you trust."""
    block = _cfg_block(cfg)
    if not configured(cfg) or not block.get("button", False):
        return None
    try:
        zot = client(cfg)
        coll = collection_key(zot, conn, cfg)
    except Exception as exc:
        log.warning("zotero buttons skipped, collection unavailable: %s", str(exc)[:120])
        return None
    targets: dict[str, list[str]] = {}
    try:
        for name, key in bucket_keys(zot, conn, cfg, coll).items():
            targets[name] = [coll, key]
    except Exception as exc:
        log.warning("zotero subcollections unavailable: %s", str(exc)[:120])
        targets = {}

    log.warning("Zotero buttons are on: the API key is being written into the HTML. "
                "Keep that folder private and never commit it.")
    items = {}
    for paper in papers:
        if paper.get("zotero_key"):
            continue
        bucket = bucket_for_topics(from_json(paper.get("topic_ids"), []) or [paper.get("best_topic")], cfg)
        keys = targets.get(bucket) or [coll]
        items[paper["id"]] = item_payload(paper, cfg, keys)
    if not items:
        return None
    return {
        "library": str(block.get("library_id")),
        "key": block.get("api_key"),
        "collection": coll,
        "items": items,
    }


def _existing(zot, paper: dict) -> str | None:
    doi = (paper.get("doi") or "").strip()
    if not doi:
        return None
    try:
        found = zot.items(q=doi, qmode="everything", limit=5)
    except Exception:
        return None
    for entry in found:
        data = entry.get("data") or {}
        if (data.get("DOI") or "").lower() == doi.lower():
            return entry.get("key")
    return None


def push_papers(conn, cfg, papers: list[dict], upload_pdf: bool = False, dry_run: bool = False) -> dict:
    if not papers:
        return {"pushed": 0, "skipped": 0, "failed": 0, "dry_run": dry_run}
    zot = None if dry_run else client(cfg)
    coll = None if dry_run else collection_key(zot, conn, cfg)
    targets: dict[str, list[str]] = {}
    if not dry_run:
        try:
            for name, key in bucket_keys(zot, conn, cfg, coll).items():
                targets[name] = [coll, key]
        except Exception as exc:
            log.warning("zotero subcollections unavailable: %s", str(exc)[:120])
    stats = {"pushed": 0, "skipped": 0, "failed": 0, "dry_run": dry_run, "keys": []}

    for paper in papers:
        if paper.get("zotero_key"):
            stats["skipped"] += 1
            continue
        if dry_run:
            log.info("would push %s -> Zotero [%s]", paper["title"][:70], ", ".join(tags_for(paper, cfg)))
            stats["pushed"] += 1
            continue
        try:
            existing = _existing(zot, paper)
            if existing:
                db.set_zotero_key(conn, paper["id"], existing)
                stats["skipped"] += 1
                continue
            bucket = bucket_for_topics(from_json(paper.get("topic_ids"), []) or [paper.get("best_topic")], cfg)
            collections = targets.get(bucket) or ([coll] if coll else [])
            item = build_item(zot, paper, collections, cfg)
            result = zot.create_items([item])
            key = _key_from(result)
            if not key:
                log.warning("zotero rejected %s: %s", paper["title"][:60], str(result)[:200])
                stats["failed"] += 1
                continue
            db.set_zotero_key(conn, paper["id"], key)
            stats["pushed"] += 1
            stats["keys"].append(key)
            if upload_pdf and paper.get("pdf_url"):
                _attach(zot, conn, paper, key, cfg)
        except Exception as exc:
            log.warning("zotero push failed for %s: %s", paper.get("title", "")[:60], exc)
            stats["failed"] += 1
    return stats


def tidy_collection(conn, cfg, dry_run: bool = True, limit: int = 300) -> dict:
    """File everything in the collection into one broad subcollection."""
    zot = client(cfg)
    parent = collection_key(zot, conn, cfg)
    keys = bucket_keys(zot, conn, cfg, parent)
    bucket_lookup = set(keys.values())
    stats = {"total": 0, "classified": 0, "skipped": 0, "failed": 0, "plan": [], "duplicates": []}
    seen: dict[str, str] = {}

    for entry in zot.everything(zot.collection_items(parent, limit=100))[:limit]:
        data = entry.get("data") or {}
        if data.get("parentItem") or data.get("deleted"):
            continue  # attachments and deleted items are not library entries
        stats["total"] += 1
        fingerprint = (data.get("DOI") or data.get("title") or "").strip().lower()
        if fingerprint and fingerprint in seen:
            stats["duplicates"].append(data.get("title") or "")
        elif fingerprint:
            seen[fingerprint] = entry.get("key")
        current = set(data.get("collections") or [])
        if current & bucket_lookup:
            stats["skipped"] += 1
            continue
        bucket = classify_text(data.get("title") or "", data.get("abstractNote") or "", cfg)
        stats["plan"].append((bucket, (data.get("title") or "")[:88]))
        if dry_run:
            stats["classified"] += 1
            continue
        key = keys.get(bucket)
        if not key:
            stats["failed"] += 1
            continue
        data["collections"] = sorted(current | {key})
        try:
            zot.update_item(entry)
            stats["classified"] += 1
        except Exception as exc:
            log.warning("could not update %s: %s", (data.get("title") or "")[:50], str(exc)[:120])
            stats["failed"] += 1
    return stats


def _attach(zot, conn, paper, parent_key: str, cfg) -> None:
    """Best effort: download the open-access PDF and attach it to the item."""
    try:
        import httpx


        url = paper.get("pdf_url")
        if not url:
            return
        target = DATA_DIR / "pdfs"
        target.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", (paper.get("title") or "paper"))[:80] + ".pdf"
        path = target / name
        if not path.exists():
            with httpx.Client(timeout=90, follow_redirects=True) as client:
                resp = client.get(url)
                resp.raise_for_status()
                path.write_bytes(resp.content)
        result = zot.attachment_simple([str(path)], parent_key)
        if isinstance(result, dict) and result.get("failure"):
            log.warning("pdf attach failed: %s", str(result["failure"])[:160])
    except Exception as exc:
        log.warning("pdf attach failed: %s", exc)


def push_rated(conn, cfg, min_relevance: int | None = None) -> dict:
    if not configured(cfg):
        return {"pushed": 0, "skipped": 0, "failed": 0, "configured": False}
    block = _cfg_block(cfg)
    threshold = int(min_relevance or block.get("auto_add_min_relevance") or 4)
    rows = conn.execute(
        """SELECT p.* FROM papers p JOIN ratings r ON r.paper_id = p.id
           WHERE r.relevance >= ? AND p.zotero_key IS NULL""",
        (threshold,),
    ).fetchall()
    papers = [dict(r) for r in rows]
    stats = push_papers(conn, cfg, papers, upload_pdf=bool(block.get("upload_pdf")), dry_run=False)
    stats["configured"] = True
    return stats


def scan_downloads(conn, cfg, dry_run: bool = False) -> dict:
    block = _cfg_block(cfg)
    watch = Path(str(block.get("watch_dir") or "~/Downloads")).expanduser()
    if not watch.exists():
        return {"found": 0, "matched": 0, "pushed": 0, "skipped": 0, "failed": 0}
    new_files = []
    for path in sorted(watch.glob("*.pdf")):
        try:
            stat = path.stat()
        except OSError:
            continue
        row = conn.execute("SELECT mtime FROM pdf_scans WHERE path = ?", (str(path),)).fetchone()
        if row and abs((row["mtime"] or 0) - stat.st_mtime) < 1:
            continue
        new_files.append((path, stat.st_mtime))

    stats = {"found": len(new_files), "matched": 0, "pushed": 0, "skipped": 0, "failed": 0}
    if not new_files:
        return stats

    todo = []
    for path, mtime in new_files:
        paper = _match_pdf(conn, path)
        if not paper:
            conn.execute(
                "INSERT INTO pdf_scans (path, mtime, status) VALUES (?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime, status=excluded.status",
                (str(path), mtime, "unmatched"),
            )
            conn.commit()
            continue
        stats["matched"] += 1
        todo.append((path, mtime, paper))

    if todo and configured(cfg):
        zot = client(cfg)
        coll = None if dry_run else collection_key(zot, conn, cfg)
        for path, mtime, paper in todo:
            try:
                if paper.get("zotero_key"):
                    stats["skipped"] += 1
                elif dry_run:
                    log.info("would attach %s to %s", path.name, paper["title"][:60])
                    stats["pushed"] += 1
                else:
                    key = _existing(zot, paper)
                    if key:
                        db.set_zotero_key(conn, paper["id"], key)
                    else:
                        result = zot.create_items([build_item(zot, paper, coll, cfg)])
                        key = None
                        for bucket in ("successful", "success"):
                            entries = result.get(bucket) if isinstance(result, dict) else None
                            if isinstance(entries, dict):
                                for value in entries.values():
                                    if isinstance(value, dict) and value.get("key"):
                                        key = value["key"]
                        if not key:
                            stats["failed"] += 1
                            continue
                        db.set_zotero_key(conn, paper["id"], key)
                    zot.attachment_simple([str(path)], key)
                    stats["pushed"] += 1
                conn.execute(
                    "INSERT INTO pdf_scans (path, mtime, status) VALUES (?,?,?) "
                    "ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime, status=excluded.status",
                    (str(path), mtime, "pushed"),
                )
                conn.commit()
            except Exception as exc:
                log.warning("zotero pdf import failed for %s: %s", path.name, exc)
                stats["failed"] += 1
    return stats


def _match_pdf(conn, path: Path) -> dict | None:
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        text = "\n".join((reader.pages[i].extract_text() or "") for i in range(min(3, len(reader.pages))))
    except Exception:
        text = ""
    for doi in DOI_RE.findall(text):
        row = conn.execute("SELECT * FROM papers WHERE doi = ?", (doi.lower().rstrip(".,;)"),)).fetchone()
        if row:
            return dict(row)
    # fall back to the first page's text against stored titles
    key = title_sig(text[:400]) if text else ""
    if key:
        for row in conn.execute("SELECT * FROM papers WHERE digest_date IS NOT NULL ORDER BY published DESC LIMIT 300"):
            if title_sig(row["title"]) and title_sig(row["title"]) in norm_title(text):
                return dict(row)
    return None

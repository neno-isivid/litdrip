from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .util import DATA_DIR, as_json

SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    id            TEXT PRIMARY KEY,
    doi           TEXT,
    arxiv_id      TEXT,
    title         TEXT NOT NULL,
    title_key     TEXT NOT NULL,
    abstract      TEXT,
    authors       TEXT,
    author_ids    TEXT,
    journal       TEXT,
    journal_short TEXT,
    published     TEXT,
    url           TEXT,
    pdf_url       TEXT,
    is_oa         INTEGER DEFAULT 0,
    sources       TEXT,
    first_seen    TEXT,
    fetched_at    TEXT,
    topic_ids     TEXT,
    score         REAL DEFAULT 0,
    novelty       REAL,
    nearest       TEXT,
    stray         INTEGER DEFAULT 0,
    tier          TEXT,
    digest_date   TEXT,
    summary       TEXT,
    summary_source TEXT,
    summary_model TEXT,
    summary_words INTEGER DEFAULT 0,
    type          TEXT,
    journal_works INTEGER DEFAULT 0,
    best_topic    TEXT,
    zotero_key    TEXT,
    zotero_added  TEXT,
    trusted       INTEGER DEFAULT 0,
    status        TEXT DEFAULT 'new'
);
CREATE INDEX IF NOT EXISTS idx_papers_digest ON papers(digest_date);
CREATE INDEX IF NOT EXISTS idx_papers_title_key ON papers(title_key);
CREATE INDEX IF NOT EXISTS idx_papers_doi ON papers(doi);

CREATE TABLE IF NOT EXISTS saves (
    item_key   TEXT PRIMARY KEY,
    doi        TEXT,
    title      TEXT,
    item_type  TEXT,
    collections TEXT,
    creators   TEXT,
    is_read    INTEGER DEFAULT 0,
    date_added TEXT,
    paper_id   TEXT,
    seen_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_saves_paper ON saves(paper_id);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS pdf_scans (
    path      TEXT PRIMARY KEY,
    mtime     REAL,
    status    TEXT,
    scanned_at TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    started    TEXT,
    finished   TEXT,
    ok         INTEGER,
    n_fetched  INTEGER,
    n_new      INTEGER,
    n_deep     INTEGER,
    n_headline INTEGER,
    n_stretch  INTEGER,
    model      TEXT,
    note       TEXT
);
"""


def db_path() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR / "litdrip.db"


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(papers)")}
    for col, decl in (
        ("type", "TEXT"),
        ("journal_works", "INTEGER DEFAULT 0"),
        ("trusted", "INTEGER DEFAULT 0"),
        ("best_topic", "TEXT"),
        ("zotero_key", "TEXT"),
        ("zotero_added", "TEXT"),
    ):
        if col not in cols:
            conn.execute(f"ALTER TABLE papers ADD COLUMN {col} {decl}")
    save_cols = {row[1] for row in conn.execute("PRAGMA table_info(saves)")}
    if save_cols and "creators" not in save_cols:
        conn.execute("ALTER TABLE saves ADD COLUMN creators TEXT")
    conn.commit()


def connect(path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or db_path()))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def find_existing(conn: sqlite3.Connection, doi: str | None, arxiv_id: str | None, tkey: str):
    if doi:
        row = conn.execute("SELECT * FROM papers WHERE doi = ?", (doi.lower(),)).fetchone()
        if row:
            return row
    if arxiv_id:
        row = conn.execute("SELECT * FROM papers WHERE arxiv_id = ?", (arxiv_id,)).fetchone()
        if row:
            return row
    return conn.execute("SELECT * FROM papers WHERE title_key = ?", (tkey,)).fetchone()


def upsert_paper(conn: sqlite3.Connection, paper: dict) -> tuple[str, bool]:
    """Insert or enrich a paper. Returns (id, is_new)."""
    tkey = paper["title_key"]
    existing = find_existing(conn, paper.get("doi"), paper.get("arxiv_id"), tkey)
    if existing:
        pid = existing["id"]
        merged = {}
        for field in ("abstract", "doi", "arxiv_id", "pdf_url", "url", "journal", "journal_short",
                      "published", "is_oa", "type", "trusted"):
            new_val = paper.get(field)
            old_val = existing[field]
            if field == "abstract":
                if len(new_val or "") > len(old_val or ""):
                    merged[field] = new_val
            elif not old_val and new_val:
                merged[field] = new_val
        if (paper.get("journal_works") or 0) > (existing["journal_works"] or 0):
            merged["journal_works"] = paper["journal_works"]
        if paper.get("trusted"):
            merged["trusted"] = 1
        if merged:
            cols = ", ".join(f"{k} = ?" for k in merged)
            conn.execute(f"UPDATE papers SET {cols} WHERE id = ?", (*merged.values(), pid))
        sources = set(filter(None, (existing["sources"] or "").split(",")))
        sources.update(filter(None, (paper.get("sources") or "").split(",")))
        conn.execute("UPDATE papers SET sources = ? WHERE id = ?", (",".join(sorted(sources)), pid))
        conn.commit()
        return pid, False

    pid = paper["id"]
    conn.execute(
        """INSERT INTO papers (id, doi, arxiv_id, title, title_key, abstract, authors, author_ids,
               journal, journal_short, published, url, pdf_url, is_oa, sources, first_seen, fetched_at,
               type, journal_works, trusted, status)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'new')""",
        (
            pid,
            (paper.get("doi") or "").lower() or None,
            paper.get("arxiv_id"),
            paper["title"],
            tkey,
            paper.get("abstract") or "",
            as_json(paper.get("authors") or []),
            as_json(paper.get("author_ids") or []),
            paper.get("journal") or "",
            paper.get("journal_short") or "",
            paper.get("published") or "",
            paper.get("url") or "",
            paper.get("pdf_url") or "",
            1 if paper.get("is_oa") else 0,
            paper.get("sources") or "",
            utc_now(),
            utc_now(),
            paper.get("type") or "",
            int(paper.get("journal_works") or 0),
            1 if paper.get("trusted") else 0,
        ),
    )
    conn.commit()
    return pid, True


def candidates(conn: sqlite3.Connection, start: str, end: str, limit: int = 200):
    return conn.execute(
        """SELECT * FROM papers
           WHERE published >= ? AND published <= ? AND digest_date IS NULL
           ORDER BY published DESC LIMIT ?""",
        (start, end, limit),
    ).fetchall()


def set_scoring(conn, pid, topic_ids, score, novelty, nearest, stray, best_topic=""):
    conn.execute(
        "UPDATE papers SET topic_ids=?, score=?, novelty=?, nearest=?, stray=?, best_topic=? WHERE id=?",
        (as_json(topic_ids), score, novelty, nearest, 1 if stray else 0, best_topic or None, pid),
    )
    conn.commit()


def set_tier(conn, pid, tier, digest_date):
    conn.execute(
        "UPDATE papers SET tier=?, digest_date=?, status=? WHERE id=?",
        (tier, digest_date, "delivered" if tier in ("deep", "headline", "stretch") else "skipped", pid),
    )
    conn.commit()


def set_summary(conn, pid, summary, source, model, words):
    conn.execute(
        "UPDATE papers SET summary=?, summary_source=?, summary_model=?, summary_words=? WHERE id=?",
        (summary, source, model, words, pid),
    )
    conn.commit()


def delivered(conn, since: str | None = None):
    sql = "SELECT * FROM papers WHERE digest_date IS NOT NULL AND tier IN ('deep','headline','stretch')"
    args: tuple = ()
    if since:
        sql += " AND published >= ?"
        args = (since,)
    return conn.execute(sql + " ORDER BY published DESC", args).fetchall()


def author_history(conn, author_name: str, limit: int = 3):
    rows = conn.execute(
        """SELECT * FROM papers
           WHERE authors LIKE ? AND digest_date IS NOT NULL
           ORDER BY published DESC LIMIT ?""",
        (f"%{author_name}%", limit),
    ).fetchall()
    return rows


def set_zotero_key(conn, pid: str, key: str) -> None:
    conn.execute(
        "UPDATE papers SET zotero_key = ?, zotero_added = ? WHERE id = ?",
        (key, utc_now(), pid),
    )
    conn.commit()


def upsert_save(conn, item: dict, seen_at: str | None = None) -> None:
    conn.execute(
        """INSERT INTO saves (item_key, doi, title, item_type, collections, creators, is_read,
               date_added, paper_id, seen_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(item_key) DO UPDATE SET
             doi=excluded.doi, title=excluded.title, item_type=excluded.item_type,
             collections=excluded.collections, creators=excluded.creators,
             is_read=excluded.is_read, date_added=excluded.date_added,
             paper_id=excluded.paper_id, seen_at=excluded.seen_at""",
        (
            item["item_key"], item.get("doi"), item.get("title"), item.get("item_type"),
            as_json(item.get("collections") or []), as_json(item.get("creators") or []),
            1 if item.get("is_read") else 0, item.get("date_added"), item.get("paper_id"),
            seen_at or utc_now(),
        ),
    )
    conn.commit()


def log_run(conn, started, ok, fetched, new, deep, headline, stretch, model, note=""):
    conn.execute(
        """INSERT INTO runs (started, finished, ok, n_fetched, n_new, n_deep, n_headline, n_stretch, model, note)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (started, utc_now(), 1 if ok else 0, fetched, new, deep, headline, stretch, model, note),
    )
    conn.commit()

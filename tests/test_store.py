from litdrip import db
from litdrip.util import title_key


def paper(doi: str, title: str, abstract: str = "", **extra) -> dict:
    data = {
        "id": f"doi:{doi}",
        "doi": doi,
        "arxiv_id": None,
        "title": title,
        "title_key": title_key(title),
        "abstract": abstract,
        "authors": ["Ada Lovelace"],
        "author_ids": [],
        "journal": "Hydrology and Earth System Sciences",
        "journal_short": "HESS",
        "published": "2026-01-02",
        "url": f"https://doi.org/{doi}",
        "pdf_url": "",
        "is_oa": True,
        "sources": "openalex",
        "type": "article",
        "journal_works": 12000,
        "trusted": True,
    }
    data.update(extra)
    return data


def test_same_doi_is_one_row(conn):
    first, new1 = db.upsert_paper(conn, paper("10.1/x", "A paper"))
    second, new2 = db.upsert_paper(conn, paper("10.1/x", "A paper"))
    assert new1 is True and new2 is False
    assert first == second
    assert conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0] == 1


def test_same_title_without_doi_merges(conn):
    a = paper("10.1/a", "Catchment memory")
    b = dict(paper("10.1/b", "Catchment memory"), doi="")
    b["id"] = "openalex:W1"
    db.upsert_paper(conn, a)
    _, is_new = db.upsert_paper(conn, b)
    assert is_new is False
    assert conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0] == 1


def test_longer_abstract_wins(conn):
    db.upsert_paper(conn, paper("10.1/c", "Title", abstract="short"))
    db.upsert_paper(conn, paper("10.1/c", "Title", abstract="a much longer abstract " * 5))
    row = conn.execute("SELECT abstract FROM papers").fetchone()
    assert len(row["abstract"]) > 50

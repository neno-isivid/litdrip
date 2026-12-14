from datetime import date

from litdrip import interest


def add_paper(conn, pid: str, topic: str, doi: str | None = None, digest: str = "2026-01-02"):
    conn.execute(
        """INSERT INTO papers (id, doi, title, title_key, topic_ids, best_topic, digest_date)
           VALUES (?,?,?,?,?,?,?)""",
        (pid, doi, f"Paper {pid}", pid, f'["{topic}"]', topic, digest),
    )
    conn.commit()


def add_save(conn, key: str, paper_id: str | None, is_read: int = 0):
    conn.execute(
        """INSERT INTO saves (item_key, title, is_read, paper_id, seen_at)
           VALUES (?,?,?,?,?)""",
        (key, key, is_read, paper_id, "2026-01-02T00:00:00+00:00"),
    )
    conn.commit()


def test_match_by_doi_then_title(conn):
    add_paper(conn, "p1", "hydro", doi="10.1/x")
    add_paper(conn, "p2", "hydro")
    by_doi, by_sig = interest._indexes(conn)
    assert interest.match(conn, {"doi": "10.1/x", "title": "whatever"}, by_doi, by_sig) == "p1"
    assert interest.match(conn, {"doi": None, "title": "Paper p2"}, by_doi, by_sig) == "p2"
    assert interest.match(conn, {"doi": None, "title": "nothing alike"}, by_doi, by_sig) is None


def test_read_saves_count_more(conn):
    add_paper(conn, "p1", "hydro")
    add_save(conn, "k1", "p1", is_read=0)
    add_save(conn, "k2", "p1", is_read=1)
    assert interest._saved_delivered(conn)["p1"] == interest.READ_BONUS


def test_affinity_rewards_saved_topics_and_damps_noise(conn):
    for i in range(8):
        add_paper(conn, f"hydro{i}", "hydro")
        add_paper(conn, f"noise{i}", "noise")
    for i in range(6):
        add_save(conn, f"k{i}", f"hydro{i}")
    mult = interest.affinity(conn, {})
    assert mult["hydro"] > 1.0
    assert mult["noise"] < 1.0
    assert 0.85 <= mult["noise"] and mult["hydro"] <= 1.2


def test_affinity_thin_data_stays_quiet(conn):
    add_paper(conn, "p1", "hydro")
    add_save(conn, "k1", "p1")
    assert interest.affinity(conn, {}) == {}


def test_report_counts_scope(conn):
    add_paper(conn, "p1", "hydro")
    add_save(conn, "k1", "p1")
    add_save(conn, "k2", None)
    rep = interest.report(conn, {}, days=7)
    assert rep["items"] == 2
    assert rep["matched"] == 1
    assert rep["delivered"] == 1
    assert isinstance(rep["topics"], list)
    assert date.today().isoformat() >= "2000-01-01"

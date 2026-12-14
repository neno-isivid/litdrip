from datetime import date

from litdrip import render


def paper(pid: str, title: str) -> dict:
    return {
        "id": pid, "title": title, "journal_short": "HESS", "published": "2026-01-02",
        "doi": "10.1/" + pid, "url": "https://doi.org/10.1/" + pid, "pdf_url": "",
        "authors_list": ["Ada Lovelace", "Alan Turing"], "topic_ids": ["hydro"],
        "novelty": 0.8, "new_to_you": True, "matched_author": False,
        "tier": "deep", "summary_source": "fulltext",
    }


def test_markdown_has_id_markers_and_no_rating_line():
    p = paper("a", "Catchment memory")
    md = render.render_markdown(date(2026, 1, 2), [p], [], {}, [], {"a": "**Gist**\n\n- x"},
                                "2026-01-02T06:30", date(2025, 12, 29))
    assert "<!-- litdrip:a -->" in md
    assert "Relevance" not in md
    assert "Interest" not in md
    assert "Ada Lovelace" in md
    assert "✨ new to you" in md


def test_html_has_no_rating_scaffolding():
    p = paper("a", "Catchment memory")
    md = render.render_markdown(date(2026, 1, 2), [p], [], {}, [], {"a": "**Gist**\n\n- x"},
                                "2026-01-02T06:30", date(2025, 12, 29))
    html = render.render_html(md, "digest")
    assert "Catchment memory" in html
    assert "Relevance" not in html
    assert "read-only" not in html.lower()


def test_headline_lines_include_authors():
    h = paper("b", "A one-liner")
    md = render.render_markdown(date(2026, 1, 2), [], [h], {"b": "does one thing"}, [],
                                {}, "now", date(2025, 12, 29))
    assert "Ada Lovelace" in md
    assert "does one thing" in md

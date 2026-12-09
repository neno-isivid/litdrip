from datetime import date

from litdrip import render
from litdrip.fulltext import safe_url


def paper(title="A paper", summary_source="abstract"):
    return {
        "id": "a", "title": title, "journal_short": "HESS", "published": "2026-01-02",
        "doi": "10.1/a", "url": "https://doi.org/10.1/a", "pdf_url": "",
        "authors_list": ["Ada Lovelace"], "topic_ids": ["hydro"], "novelty": 0.5,
        "new_to_you": False, "matched_author": False, "tier": "deep",
        "summary_source": summary_source,
    }


def render_md(summary="**Gist**\n\n- fine", p=None):
    p = p or paper()
    return render.render_markdown(date(2026, 1, 2), [p], [], {}, [],
                                  {"a": summary}, "now", date(2025, 12, 29))


def test_metadata_html_is_stripped():
    html = render.render_html(render_md(p=paper('<img src=x onerror="alert(1)">Catchment')), "d")
    assert "<img" not in html
    assert "onerror" not in html


def test_summary_script_tags_are_stripped():
    html = render.render_html(render_md("**Gist**\n\n- <script>alert(1)</script> ok"), "d")
    assert "<script>alert" not in html


def test_javascript_links_are_stripped():
    html = render.render_html(render_md("**Gist**\n\n- [click](javascript:alert(1))"), "d")
    assert "javascript:" not in html


def test_zotero_payload_cannot_break_out_of_script():
    payload = {
        "library": "1", "key": "k", "collection": "c",
        "items": {"a": {"title": "</script><script>alert(1)</script>"}},
    }
    html = render.render_html(render_md(), "d", zotero=payload)
    assert html.count("</script>") == 2  # only our two script tags


def test_safe_url_blocks_local_targets():
    for url in ("http://127.0.0.1/x", "http://localhost:8080/", "http://10.0.0.5/",
                "http://169.254.169.254/latest/meta-data", "http://[::1]/", "file:///etc/passwd",
                "http://printer.local/", "http://foo.internal/"):
        assert safe_url(url) is False, url


def test_safe_url_allows_public_literal():
    assert safe_url("https://1.1.1.1/paper.pdf") is True

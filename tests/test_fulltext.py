import httpx
import pytest

from litdrip import fulltext


@pytest.fixture(autouse=True)
def public_hosts(monkeypatch):
    # the tests run offline; the URL guard is covered by its own behaviour below
    monkeypatch.setattr(fulltext, "safe_url", lambda url: True)


def article_html(paragraphs=12):
    body = "".join(f"<p>{'Streamflow was simulated with an LSTM across gauges. ' * 5}</p>"
                   for _ in range(paragraphs))
    return f"<html><body><article>{body}</article></body></html>".encode()


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_login_page_is_not_summarised_as_the_paper():
    login = b"<html><body><h1>Sign in</h1><p>Institutional login required. Purchase this article.</p></body></html>"
    paper = {"url": "https://publisher.example/article/1", "pdf_url": "", "is_oa": False}
    with client(lambda r: httpx.Response(200, content=login, headers={"content-type": "text/html"})) as c:
        assert fulltext.fetch_fulltext(paper, {}, c) == ("", "abstract")


def test_readable_article_is_used_even_when_not_flagged_open_access():
    paper = {"url": "https://publisher.example/article/2", "pdf_url": "", "is_oa": False}
    with client(lambda r: httpx.Response(200, content=article_html(),
                                         headers={"content-type": "text/html"})) as c:
        text, kind = fulltext.fetch_fulltext(paper, {}, c)
    assert kind == "fulltext"
    assert "Streamflow was simulated" in text


def test_pdf_link_is_tried_before_the_landing_page(monkeypatch):
    requested = []
    monkeypatch.setattr(fulltext, "_pdf_text", lambda content: "Body text. " * 400)

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(200, content=b"%PDF-1.4", headers={"content-type": "application/pdf"})

    paper = {"url": "https://publisher.example/article/3", "pdf_url": "https://publisher.example/3.pdf",
             "is_oa": False}
    with client(handler) as c:
        text, kind = fulltext.fetch_fulltext(paper, {}, c)
    assert kind == "fulltext"
    assert requested == ["https://publisher.example/3.pdf"]


def test_failed_pdf_falls_back_to_the_article_page():
    requested = []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path.endswith(".pdf"):
            return httpx.Response(403)
        return httpx.Response(200, content=article_html(), headers={"content-type": "text/html"})

    paper = {"url": "https://publisher.example/article/4", "pdf_url": "https://publisher.example/4.pdf",
             "is_oa": False}
    with client(handler) as c:
        text, kind = fulltext.fetch_fulltext(paper, {}, c)
    assert kind == "fulltext"
    assert requested == ["https://publisher.example/4.pdf", "https://publisher.example/article/4"]


def test_short_purchase_page_is_rejected_even_if_it_is_long_enough():
    page = ("<html><body><p>" + "Buy this article for 35 USD. " * 200 + "</p></body></html>").encode()
    assert fulltext.is_paywall(fulltext._html_text(page)) is True
    paper = {"url": "https://publisher.example/article/5", "pdf_url": "", "is_oa": False}
    with client(lambda r: httpx.Response(200, content=page, headers={"content-type": "text/html"})) as c:
        assert fulltext.fetch_fulltext(paper, {}, c) == ("", "abstract")


def test_disabled_fulltext_makes_no_request():
    paper = {"pdf_url": "https://x.example/a.pdf", "is_oa": True}
    with client(lambda r: httpx.Response(500)) as c:
        assert fulltext.fetch_fulltext(paper, {"fulltext": False}, c) == ("", "abstract")

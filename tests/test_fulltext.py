import httpx

from litdrip import fulltext


def test_closed_paper_is_never_requested(monkeypatch):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        return httpx.Response(200, content=b"%PDF-1.4 login page")

    paper = {"url": "https://publisher.example/article/1", "pdf_url": "https://publisher.example/1.pdf",
             "is_oa": False}
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        text, kind = fulltext.fetch_fulltext(paper, {}, client)
    assert (text, kind) == ("", "abstract")
    assert requested == []


def test_disabled_fulltext_makes_no_request():
    paper = {"pdf_url": "https://x.example/a.pdf", "is_oa": True}
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as client:
        assert fulltext.fetch_fulltext(paper, {"fulltext": False}, client) == ("", "abstract")

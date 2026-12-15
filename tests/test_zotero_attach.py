from litdrip import fulltext, zotero


class FakeZotero:
    def __init__(self):
        self.attached = []

    def attachment_simple(self, files, parent):
        self.attached.append(files)
        return {"success": {"0": "KEY"}}


def test_login_page_is_never_attached(monkeypatch, tmp_path):
    monkeypatch.setattr(zotero, "DATA_DIR", tmp_path)
    monkeypatch.setattr(fulltext, "safe_url", lambda url: True)
    monkeypatch.setattr(fulltext, "_download",
                        lambda client, url: (b"<html><body>Sign in to access this article</body></html>",
                                             "text/html"))
    zot = FakeZotero()
    paper = {"title": "A paper", "pdf_url": "https://publisher.example/a.pdf"}
    zotero._attach(zot, None, paper, "PARENT", {})
    assert zot.attached == []
    assert not any((tmp_path / "pdfs").glob("*.pdf"))


def test_real_pdf_is_attached(monkeypatch, tmp_path):
    monkeypatch.setattr(zotero, "DATA_DIR", tmp_path)
    monkeypatch.setattr(fulltext, "safe_url", lambda url: True)
    monkeypatch.setattr(fulltext, "_download", lambda client, url: (b"%PDF-1.7 body", "application/pdf"))
    zot = FakeZotero()
    zotero._attach(zot, None, {"title": "A paper", "pdf_url": "https://publisher.example/a.pdf"}, "PARENT", {})
    assert len(zot.attached) == 1

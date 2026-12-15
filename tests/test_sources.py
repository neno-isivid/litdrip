import httpx

from litdrip import sources


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_openalex_retries_on_rate_limit_then_returns_results(monkeypatch):
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"results": [{"id": "W1"}]})

    results = sources._openalex(client(handler), {"contact_email": "a@b.c"}, {"filter": "x"})
    assert results == [{"id": "W1"}]
    assert len(calls) == 2
    assert calls[0].url.params["mailto"] == "a@b.c"


def test_openalex_error_payload_returns_empty(monkeypatch):
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    def handler(request):
        return httpx.Response(200, json={"error": "bad filter", "message": "nope"})

    assert sources._openalex(client(handler), {}, {}) == []


def test_openalex_gives_up_after_three_failures(monkeypatch):
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    def handler(request):
        return httpx.Response(500)

    assert sources._openalex(client(handler), {}, {}) == []


def test_normalize_keys_by_lowercase_doi_and_reads_journal_weight():
    journal_map = {"1027-5606": {"short": "HESS", "weight": 1.0}}
    item = {
        "id": "https://openalex.org/W9",
        "display_name": "A <i>test</i> paper",
        "doi": "https://doi.org/10.5194/HESS-1-1",
        "publication_date": "2026-01-02",
        "primary_location": {"source": {"issn": ["1027-5606"], "display_name": "HESS"}},
        "authorships": [{"author": {"display_name": "Ada Lovelace", "id": "https://openalex.org/A1"}}],
        "abstract_inverted_index": {"We": [0], "measure": [1]},
    }
    paper = sources.normalize_openalex(item, journal_map)
    assert paper["id"] == "doi:10.5194/hess-1-1"
    assert paper["title"] == "A test paper"
    assert paper["journal_short"] == "HESS"
    assert paper["trusted"] is True
    assert paper["abstract"] == "We measure"


def test_normalize_rejects_untitled_items():
    assert sources.normalize_openalex({"display_name": "   "}, {}) is None

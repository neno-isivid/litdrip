from datetime import date

from litdrip.score import score_papers, select

TOPICS = [
    {"id": "hydro", "label": "Hydrology", "weight": 1.1,
     "keywords": ["streamflow", "rainfall-runoff", "catchment"]},
    {"id": "ai-hydro", "label": "AI hydrology", "weight": 1.15,
     "keywords": ["lstm", "deep learning"], "require_any": ["streamflow", "catchment"]},
    {"id": "news", "label": "LLM news", "weight": 0.55, "news_section": True,
     "keywords": ["language model", "benchmark"]},
]
JOURNALS = [{"name": "HESS", "short": "HESS", "weight": 1.0}]


def row(pid: str, title: str, abstract: str = "", journal_short: str = "") -> dict:
    return {
        "id": pid, "doi": pid.replace("doi:", ""), "arxiv_id": None,
        "title": title, "title_key": pid, "abstract": abstract,
        "authors": "[]", "journal": journal_short, "journal_short": journal_short,
        "published": date.today().isoformat(), "url": "", "pdf_url": "",
        "is_oa": False, "sources": "openalex", "type": "article",
        "journal_works": 5000, "trusted": True,
    }


def test_field_paper_beats_generic_llm_paper():
    papers = [
        row("doi:1", "LSTM streamflow forecasting in alpine catchments",
            "A catchment study with rainfall-runoff experiments.", "HESS"),
        row("doi:2", "Benchmarking language models on reasoning",
            "We benchmark a language model on reasoning tasks.", "arXiv"),
    ]
    scored = score_papers(papers, TOPICS, [], JOURNALS, [], {}, {}, date.today())
    by_id = {p["id"]: p for p in scored}
    assert by_id["doi:1"]["score"] > by_id["doi:2"]["score"]
    assert by_id["doi:2"]["news_only"] is True
    assert by_id["doi:1"]["news_only"] is False


def test_domain_gate_blocks_ai_papers_without_domain_terms():
    papers = [row("doi:3", "Deep learning agents for web navigation",
                  "An LSTM baseline and deep learning ablations.")]
    scored = score_papers(papers, TOPICS, [], JOURNALS, [], {}, {}, date.today())
    assert "ai-hydro" not in scored[0]["topic_ids"]


def test_author_papers_are_selected_first():
    papers = [
        row("doi:4", "Some unrelated title", "short"),
        row("doi:5", "Followed author paper", "a" * 400),
    ]
    papers[1]["authors"] = '["Frederik Kratzert"]'
    scored = score_papers(papers, TOPICS, [], JOURNALS,
                          [{"name": "Frederik Kratzert", "status": "follow"}], {}, {}, date.today())
    deep, _, _ = select(scored, max_deep=1, max_headlines=5, author_always_deep=True,
                        stretch_pool=[], stretch_n=0, min_deep_score=0.0)
    assert deep and deep[0]["id"] == "doi:5"

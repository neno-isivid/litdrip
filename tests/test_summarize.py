from litdrip.summarize import DEPTHS, build_deep_prompt, resolve_depth


def paper():
    return {
        "title": "A paper", "authors_list": ["Ada Lovelace"], "journal": "HESS",
        "published": "2026-01-02", "doi": "10.1/x", "url": "https://doi.org/10.1/x",
        "abstract": "An abstract.", "sources": "openalex",
    }


def test_aliases():
    assert resolve_depth("in-depth") == "deep"
    assert resolve_depth("S") == "short"
    assert resolve_depth(None) == "medium"
    assert resolve_depth("nonsense") == "medium"


def test_depth_changes_word_targets():
    short = build_deep_prompt(paper(), {}, "", "short")
    deep = build_deep_prompt(paper(), {}, "", "deep")
    assert "60-90 words" in short
    assert "260-380 words" in deep
    assert DEPTHS["short"]["bullets"] == 2
    assert "two bullets" in short
    assert "three or four bullets" in deep


def test_fulltext_uses_longer_target():
    prompt = build_deep_prompt(paper(), {}, "full text " * 50, "medium")
    assert "180-300 words" in prompt
    assert "abstract only" not in prompt.lower()

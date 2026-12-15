from litdrip import summarize
from litdrip.summarize import FLAG_LINE, summarize_deep, unsupported_numbers


def paper():
    return {"title": "Streamflow at 3,400 gauges", "abstract": "We use 3,400 gauges and 0.91 NSE.",
            "published": "2026-01-02", "doi": "10.1/x"}


def test_numbers_in_source_pass_with_separator_variants():
    source = ["Covers 3400 gauges, 0.5 mm of rain and a score of 12.4 in 2020."]
    assert unsupported_numbers("3,400 gauges, 0,5 mm, 12.4 and 2020", source) == []


def test_invented_numbers_are_reported_once():
    missing = unsupported_numbers("Improves NSE by 0.07 over 0.07 baselines", ["NSE 0.91"])
    assert missing == ["0.07"]


def test_single_digits_are_not_checked():
    assert unsupported_numbers("two of 3 models", []) == []


def test_clean_summary_is_returned_unchanged(monkeypatch):
    calls = []

    def fake(prompt, model, fallback, timeout):
        calls.append(prompt)
        return "**Gist**\n- Covers 3,400 gauges.\n**What they did**\nUses 0.91 NSE."

    monkeypatch.setattr(summarize, "run_llm", fake)
    text = summarize_deep(paper(), {}, {"model": "m"}, "", "medium")
    assert len(calls) == 1
    assert "⚠" not in text


def test_invented_number_triggers_one_rewrite_that_fixes_it(monkeypatch):
    replies = iter([
        "**What they did**\nImproves the score by 0.07.",
        "**What they did**\nImproves the score, the gain is not quantified in the text.",
    ])
    prompts = []

    def fake(prompt, model, fallback, timeout):
        prompts.append(prompt)
        return next(replies)

    monkeypatch.setattr(summarize, "run_llm", fake)
    text = summarize_deep(paper(), {}, {"model": "m"}, "", "medium")
    assert len(prompts) == 2
    assert "REWRITE NOTE" in prompts[1] and "0.07" in prompts[1]
    assert "⚠" not in text


def test_remaining_invented_numbers_are_flagged_not_dropped(monkeypatch):
    monkeypatch.setattr(summarize, "run_llm", lambda *a, **k: "**What they did**\nGains of 4.2 points.")
    text = summarize_deep(paper(), {}, {"model": "m"}, "", "medium")
    assert text.startswith(FLAG_LINE.format(numbers="4.2"))
    assert "Gains of 4.2 points." in text


def test_context_numbers_count_as_sourced(monkeypatch):
    ctx = {"profile": "I work on 2019 baselines.", "nearest": [], "author_rows": []}
    monkeypatch.setattr(summarize, "run_llm", lambda *a, **k: "**What they did**\nAs in 2019.")
    text = summarize_deep(paper(), ctx, {"model": "m"}, "", "medium")
    assert "⚠" not in text

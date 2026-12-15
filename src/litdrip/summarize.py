from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed

from .llm import run_llm
from .util import log, read_time_words

DEEP_TEMPLATE = """You are writing one entry in a researcher's daily paper digest.

READER PROFILE
{profile}

THE PAPER
Title: {title}
Authors: {authors}
Venue: {journal} ({kind})
Published: {published}
DOI: {doi}
Link: {url}

Abstract:
{abstract}

{fulltext_block}
{context_block}
INSTRUCTIONS
- Reader knows hydrology and ML well. Skip textbook explanation of LSTMs, NSE/KGE, catchments.
- Use numbers (basins, years, metrics, gains) only if they appear in the text above. Never invent data, datasets, results or citations.
- If no full text was provided, do not describe methods in detail you cannot see; stay at what the abstract supports and keep it shorter.
- Be concrete. A negative or incremental result should be said plainly.
- The last section is context, not advice. State what is new relative to prior work and what the paper does and does not establish. No second person, no "you should", no "worth reading/skimming", no verdict on whether it is useful to them. They draw that conclusion themselves.
- Only refer to studies that appear in the material above (the reader's closest prior reads, earlier papers by this author, or citations visible in the excerpt). Do not name other authors or papers from memory; if no prior work is visible, describe it generically.
- Never add a Relevance/Interest score, a read-likelihood verdict, or a closing offer. The digest template adds nothing after your text: stop when the third section ends.

OUTPUT FORMAT — exactly these three bold labels, no title, no preamble, no code fences:
**Gist**
- {bullet_hint}
**What they did**
{what_len}
**What is actually new**
{why_len}
"""

DEPTHS = {
    "short": {
        "bullets": 2,
        "bullet_hint": "two bullets, max 14 words each — only what is essential",
        "what": "one tight paragraph, 60-90 words: the data, the method, the headline number",
        "what_full": "one tight paragraph, 90-120 words: the data, the method, the headline number",
        "why": "40-60 words: what is new, and the single main limitation",
    },
    "medium": {
        "bullets": 3,
        "bullet_hint": "three bullets, max 18 words each, the third may be the limitation",
        "what": "one paragraph of 110-170 words",
        "what_full": "one or two paragraphs, 180-300 words in total",
        "why": "80-140 words, no more",
    },
    "deep": {
        "bullets": 4,
        "bullet_hint": "three or four bullets, max 20 words each",
        "what": "two or three paragraphs, 260-380 words in total: data, setup, baselines, results with numbers, and what was not tested",
        "what_full": "two or three paragraphs, 300-450 words in total: data, setup, baselines, results with numbers, and what was not tested",
        "why": "120-180 words: what is new relative to prior work, what it does not establish, and what would falsify it",
    },
}

DEPTH_ALIASES = {
    "short": "short", "s": "short", "brief": "short",
    "medium": "medium", "m": "medium", "normal": "medium", "default": "medium",
    "deep": "deep", "d": "deep", "in-depth": "deep", "in_depth": "deep", "indepth": "deep", "long": "deep",
}


def resolve_depth(value: str | None) -> str:
    return DEPTH_ALIASES.get(str(value or "medium").strip().lower(), "medium")

NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")

REWRITE_NOTE = """

REWRITE NOTE: the draft below used numbers that do not appear in the material above: {numbers}.
Rewrite it in the same format. Describe those results in words or drop them. Use only numbers
that appear in the material above.
"""

FLAG_LINE = "> ⚠ Numbers not found in the paper text or abstract, check them against the source: {numbers}"


def _number_keys(token: str) -> set[str]:
    """A number as written, and with separators removed, so 0,5 / 0.5 and 1.234 / 1234 agree."""
    return {token.replace(",", "."), re.sub(r"[.,]", "", token)}


def unsupported_numbers(text: str, sources: list[str]) -> list[str]:
    """Numbers in `text` that appear nowhere in `sources`. Single digits are skipped as noise."""
    known: set[str] = set()
    for source in sources:
        for token in NUMBER_RE.findall(source or ""):
            known |= _number_keys(token)
    missing: list[str] = []
    for token in NUMBER_RE.findall(text or ""):
        if len(token) == 1 or _number_keys(token) & known:
            continue
        if token not in missing:
            missing.append(token)
    return missing


def _material(paper: dict, ctx: dict, fulltext: str) -> list[str]:
    """Everything the model was given that may legitimately contain a number."""
    parts = [paper.get("title") or "", paper.get("abstract") or "", paper.get("published") or "",
             paper.get("doi") or "", fulltext or "", ctx.get("profile") or ""]
    for row in (ctx.get("nearest") or []) + (ctx.get("author_rows") or []):
        parts.append(f"{row.get('title', '')} {row.get('published', '')}")
    return parts


HEADLINE_TEMPLATE = """For each numbered paper below, write one line (max 16 words) saying what it actually is or does.
Plain, specific, no hype, no marketing words, do not just restate the title. If the abstract is missing, say what the title implies in neutral terms.
Return only lines in the form "1. <text>", one per paper, no preamble.

{papers}
"""


def _fmt_paper_list(papers: list[dict]) -> str:
    lines = []
    for i, paper in enumerate(papers, 1):
        abstract = (paper.get("abstract") or "")[:700]
        lines.append(
            f"{i}. {paper.get('title','')} — {paper.get('journal_short') or paper.get('journal','')} "
            f"({paper.get('published','')})\n   {abstract}"
        )
    return "\n".join(lines)


def _clean(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```[a-z]*\n|```$", "", text).strip()
    lines = text.splitlines()
    while lines and (lines[0].startswith("#") or not lines[0].strip()):
        lines.pop(0)
    text = "\n".join(lines).strip()
    # drop a self-assigned rating or verdict the model sometimes appends
    text = re.sub(
        r"\n+\s*(?:\*\*)?(Relevance|Interest|Read likelihood|Verdict|Rating)(?:\*\*)?\s*:.*$",
        "", text, flags=re.I | re.S,
    ).strip()
    # blank line before and after each bold label, so lists render as lists
    labels = r"(?:Gist|What they did|What is actually new|Why it matters for me)"
    text = re.sub(rf"(?<!\n)\n(\*\*{labels}\*\*)", r"\n\n\1", text)
    text = re.sub(rf"(\*\*{labels}\*\*)[ \t]*(?!\n)", r"\1\n", text)
    text = re.sub(rf"(\*\*{labels}\*\*)\n(?!\n)", r"\1\n\n", text)
    # normalise label lines the model may have written as plain text
    for label in ("Gist", "What they did", "What is actually new", "Why it matters for me"):
        text = re.sub(rf"^[ \t]*(?:\*\*)?{re.escape(label)}(?:\*\*)?[ \t]*:?[ \t]*$", f"**{label}**", text, flags=re.M)
    text = text.replace("**Why it matters for me**", "**What is actually new**")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def build_deep_prompt(paper: dict, ctx: dict, fulltext: str = "", depth: str = "medium") -> str:
    depth = resolve_depth(depth)
    level = DEPTHS[depth]
    authors = paper.get("authors_list") or []
    author_str = ", ".join(authors[:4]) + (" et al." if len(authors) > 4 else "")
    if fulltext:
        fulltext_block = "FULL TEXT EXCERPT (may be trimmed):\n" + fulltext + "\n"
        what_len = level["what_full"]
    else:
        fulltext_block = "(No full text available — abstract only.)\n"
        what_len = level["what"]

    context_lines = []
    nearest = ctx.get("nearest") or []
    if nearest:
        context_lines.append("CLOSEST THINGS THEY HAVE ALREADY READ:")
        for row in nearest:
            context_lines.append(f"- {row.get('title','')} ({row.get('published','')})")
    author_rows = ctx.get("author_rows") or []
    if author_rows:
        context_lines.append("\nEARLIER WORK BY THIS AUTHOR IN THEIR DIGEST:")
        for row in author_rows:
            context_lines.append(f"- {row.get('title','')} ({row.get('published','')})")
    if ctx.get("stretch"):
        context_lines.append(
            "\nThis one is a stretch pick: outside their usual reading. In the last section, say which field "
            "it comes from and what its central claim is, without arguing that they should read it."
        )
    context_block = "\n".join(context_lines) + "\n" if context_lines else ""

    return DEEP_TEMPLATE.format(
        profile=(ctx.get("profile") or "").strip(),
        title=paper.get("title", ""),
        authors=author_str or "unknown",
        journal=paper.get("journal") or paper.get("journal_short") or "",
        kind="preprint" if str(paper.get("sources", "")).find("arxiv") >= 0 else "peer-reviewed",
        published=paper.get("published", ""),
        doi=paper.get("doi") or "none",
        url=paper.get("url", ""),
        abstract=(paper.get("abstract") or "No abstract available.")[:4000],
        fulltext_block=fulltext_block,
        context_block=context_block,
        bullet_hint=level["bullet_hint"],
        what_len=what_len,
        why_len=level["why"],
    )


def summarize_deep(paper: dict, ctx: dict, settings, fulltext: str = "", depth: str | None = None) -> str:
    prompt = build_deep_prompt(paper, ctx, fulltext, depth or settings.get("summary_depth") or "medium")
    model, fallback = settings.get("model"), settings.get("model_fallback")
    timeout = int(settings.get("llm_timeout_seconds", 420))
    text = _clean(run_llm(prompt, model, fallback, timeout))

    material = _material(paper, ctx, fulltext)
    missing = unsupported_numbers(text, material)
    if missing:
        log.info("%s: %d number(s) not in the source, asking for a rewrite",
                 (paper.get("title") or "")[:60], len(missing))
        redo = prompt + REWRITE_NOTE.format(numbers=", ".join(missing)) + "\n\nDRAFT TO REWRITE:\n" + text
        second = _clean(run_llm(redo, model, fallback, timeout))
        second_missing = unsupported_numbers(second, material)
        if len(second_missing) <= len(missing):
            text, missing = second, second_missing
    if missing:
        log.warning("%s: unverified numbers remain: %s", (paper.get("title") or "")[:60], ", ".join(missing))
        text = FLAG_LINE.format(numbers=", ".join(missing)) + "\n\n" + text
    return text


def summarize_all(papers: list[dict], contexts: dict[str, dict], fulltexts: dict[str, str], settings) -> dict[str, str]:
    out: dict[str, str] = {}
    workers = max(1, int(settings.get("llm_concurrency", 5)))
    depth = resolve_depth(settings.get("summary_depth"))

    def work(paper):
        return paper["id"], summarize_deep(paper, contexts.get(paper["id"], {}), settings,
                                            fulltexts.get(paper["id"], ""), depth)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, p): p for p in papers}
        for future in as_completed(futures):
            paper = futures[future]
            try:
                pid, text = future.result()
                out[pid] = text
                log.info("summarised %s (%s words)", paper["title"][:60], read_time_words(text))
            except Exception as exc:
                log.warning("summary failed for %s: %s", paper.get("title", "")[:60], exc)
    return out


def summarize_headlines(papers: list[dict], settings) -> dict[str, str]:
    if not papers:
        return {}
    prompt = HEADLINE_TEMPLATE.format(papers=_fmt_paper_list(papers))
    text = run_llm(
        prompt,
        settings.get("model"),
        settings.get("model_fallback"),
        int(settings.get("llm_timeout_seconds", 420)),
    )
    out: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"\s*(\d+)[.)]\s*(.+)", line)
        if not match:
            continue
        idx = int(match.group(1)) - 1
        if 0 <= idx < len(papers):
            out[papers[idx]["id"]] = match.group(2).strip()
    return out

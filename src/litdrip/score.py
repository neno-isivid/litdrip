from __future__ import annotations

import math
import re
from datetime import date

from .util import from_json, log, title_sig

MIN_ABSTRACT = 180
SKIP_TYPES = {"dataset", "software", "erratum", "editorial", "paratext", "component",
              "peer-review", "retraction", "letter", "other"}
REPO_DOI = ("10.5281/", "10.6084/")
REPO_NAMES = ("zenodo", "figshare", "research square", "ssrn")
PARATEXT = re.compile(
    r"^(correction|corrigendum|erratum|retraction|retracted|reply to|comment on|response to|"
    r"code and data|data and code|data for|supplementary|book review|editorial|preface|"
    r"introduction to the special|special issue)",
    re.I,
)


def _has(text: str, keyword: str) -> bool:
    kw = keyword.lower().strip()
    if not kw:
        return False
    return kw in text


def _author_match(names: list[str], followed: list[dict]) -> tuple[bool, str]:
    lowered = [n.lower() for n in names]
    for author in followed:
        name = (author.get("name") or "").lower()
        if not name:
            continue
        surname = name.split()[-1]
        boundary = re.compile(rf"\b{re.escape(surname)}\b")
        for candidate in lowered:
            if candidate == name or (len(surname) > 3 and boundary.search(candidate)):
                return True, author.get("name") or name
    return False, ""


def _lab_match(names: list[str], labs: list[dict]) -> tuple[bool, str]:
    """A lab counts when at least two of its members share the paper."""
    lowered = [n.lower() for n in names]
    for lab in labs:
        members = [(m or "").split()[-1].lower() for m in (lab.get("members") or []) if m]
        members = [m for m in members if len(m) > 3]
        hits = {m for m in members if any(re.search(rf"\b{re.escape(m)}\b", c) for c in lowered)}
        if len(hits) >= 2:
            return True, lab.get("name") or ", ".join(lab.get("members") or [])
    return False, ""


def score_papers(rows, topics, stretch, journal_cfg, author_cfg, topic_affinity, author_affinity,
                 reference: date, labs: list[dict] | None = None) -> list[dict]:
    journal_by_key: dict[str, dict] = {}
    for j in journal_cfg:
        if j.get("short"):
            journal_by_key[j["short"].lower()] = j
        if j.get("name"):
            journal_by_key[j["name"].lower()] = j

    followed = [a for a in author_cfg if (a.get("status") or "follow") != "downweight"]
    news_ids = {t["id"] for t in topics if t.get("news_section")} or {"llm-news"}

    scored: list[dict] = []
    for row in rows:
        paper = dict(row)
        title = (paper.get("title") or "").lower()
        abstract = (paper.get("abstract") or "").lower()
        paper["authors_list"] = from_json(paper.get("authors"), [])

        if PARATEXT.match(title):
            continue
        if (paper.get("type") or "").lower() in SKIP_TYPES:
            continue
        doi = (paper.get("doi") or "").lower()
        if doi.startswith(REPO_DOI):
            continue
        journal_name = (paper.get("journal") or "").lower()
        if any(name in journal_name for name in REPO_NAMES):
            continue

        topic_values: dict[str, float] = {}
        topic_ids: list[str] = []
        for topic in topics:
            require = topic.get("require_any") or []
            if require and not any(_has(f"{title} {abstract}", term) for term in require):
                continue
            hits_t = sum(1 for kw in topic.get("keywords", []) if _has(title, kw))
            hits_a = sum(1 for kw in topic.get("keywords", []) if _has(abstract, kw))
            if hits_t == 0 and hits_a == 0:
                continue
            # title hits are worth far more than abstract mentions, and the
            # exponential keeps keyword-stuffed abstracts from saturating.
            strength = 3.0 * hits_t + 1.4 * hits_a
            raw = 1.0 - math.exp(-strength / 4.0)
            topic_ids.append(topic["id"])
            topic_values[topic["id"]] = raw * float(topic.get("weight", 1.0))

        stray = False
        for topic in stretch:
            hits_t = sum(1 for kw in topic.get("keywords", []) if _has(title, kw))
            hits_a = sum(1 for kw in topic.get("keywords", []) if _has(abstract, kw))
            if hits_t or hits_a >= 2:
                stray = True
                topic_ids.append(topic["id"])
                break

        matched_author, matched_name = _author_match(paper["authors_list"], followed)
        matched_lab, lab_name = _lab_match(paper["authors_list"], labs or [])

        primary_topic = max(topic_values, key=topic_values.get) if topic_values else None
        primary = topic_values.get(primary_topic, 0.0) if primary_topic else 0.0
        breadth = min(2, max(0, len(topic_values) - 1)) * 0.10

        journal = journal_by_key.get((paper.get("journal_short") or "").lower()) or journal_by_key.get(
            (paper.get("journal") or "").lower(), {}
        )
        journal_w = float(journal.get("weight", 0.55))

        try:
            pub = date.fromisoformat(paper.get("published") or "")
            age = max(0, (reference - pub).days)
        except ValueError:
            age = 5
        recency = max(0.55, 1.0 - 0.055 * age)

        affinity = 1.0
        if primary_topic in topic_affinity:
            affinity *= topic_affinity[primary_topic]
        if matched_name and matched_name in author_affinity:
            affinity *= author_affinity[matched_name]

        score = (
            1.55 * primary * affinity
            + breadth
            + 0.28 * (1.0 if matched_author else 0.0)
            + 0.15 * (1.0 if matched_lab else 0.0)
            + 0.18 * journal_w
            + 0.08 * recency
        )
        if primary < 0.12 and not matched_author:
            score *= 0.35
        # Anything outside the curated journal list must earn its place through
        # OpenAlex's own core/DOAJ flags, otherwise a broad search drags in
        # predatory journals, theses and repository deposits.
        if not journal and not paper.get("trusted"):
            score *= 0.45

        news_only = bool(topic_ids) and set(topic_ids) <= news_ids

        paper.update({
            "score": round(score, 4),
            "topic_ids": topic_ids,
            "best_topic": primary_topic,
            "matched_author": matched_author,
            "matched_author_name": matched_name,
            "matched_lab": matched_lab,
            "matched_lab_name": lab_name,
            "stray": stray,
            "news_only": news_only,
        })
        scored.append(paper)

    scored.sort(key=lambda p: p["score"], reverse=True)
    return scored


def compute_novelty(history_rows, current: list[dict]) -> dict[str, tuple[float, list[str]]]:
    """Novelty = 1 - cosine similarity to the nearest previously delivered paper.

    Returns {paper_id: (novelty, [up to three closest prior titles])}.
    """
    out: dict[str, tuple[float, list[str]]] = {}
    history = [r for r in history_rows if (r["title"] or "")]
    if len(history) < 5 or not current:
        return out
    try:
        import numpy as np
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        hist_docs = [f"{r['title']} {r['abstract'] or ''}" for r in history]
        cur_docs = [f"{p['title']} {p['abstract'] or ''}" for p in current]
        vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True, min_df=1)
        matrix = vec.fit_transform(hist_docs + cur_docs)
        hist_m = matrix[: len(hist_docs)]
        cur_m = matrix[len(hist_docs):]
        sims = cosine_similarity(cur_m, hist_m)
        for idx, paper in enumerate(current):
            row = sims[idx]
            order = np.argsort(row)[::-1][:3]
            titles = [history[int(j)]["title"] for j in order if row[int(j)] > 0.02]
            out[paper["id"]] = (round(float(1.0 - row[int(order[0])]), 3), titles)
    except Exception as exc:  # pragma: no cover - sklearn edge cases
        log.warning("novelty computation failed: %s", exc)
    return out


def _sig(paper: dict) -> str:
    return title_sig(paper.get("title") or "")


def select(scored: list[dict], max_deep: int, max_headlines: int, author_always_deep: bool,
           stretch_pool: list[dict], stretch_n: int, max_news: int = 8,
           min_deep_score: float = 0.0, min_headline_score: float = 0.0,
           recent_sigs: set[str] | None = None):
    recent_sigs = recent_sigs or set()
    deep: list[dict] = []
    pool = [p for p in scored if not p.get("news_only") and _sig(p) not in recent_sigs]

    if author_always_deep:
        for paper in pool:
            if (paper["matched_author"] and paper.get("best_topic")
                    and paper["score"] >= min_deep_score and len(deep) < max_deep):
                deep.append(paper)

    deep_ids = {p["id"] for p in deep}
    for paper in pool:
        if len(deep) >= max_deep:
            break
        if paper["id"] in deep_ids:
            continue
        if paper["score"] < min_deep_score:
            continue
        if len(paper.get("abstract") or "") < MIN_ABSTRACT and not paper["matched_author"]:
            continue
        deep.append(paper)
        deep_ids.add(paper["id"])

    # a quiet day should still produce a digest: fall back to the best remaining
    # topical papers if the score floor left us with almost nothing
    if len(deep) < min(4, len(pool), max_deep):
        for paper in pool:
            if len(deep) >= 4:
                break
            if paper["id"] in deep_ids or paper.get("news_only") or not paper.get("best_topic"):
                continue
            deep.append(paper)
            deep_ids.add(paper["id"])

    headlines: list[dict] = []
    news_count = 0
    seen_sigs = {_sig(p) for p in deep}
    for paper in scored:
        if len(headlines) >= max_headlines:
            break
        if paper["id"] in deep_ids:
            continue
        if paper["score"] < min_headline_score:
            continue
        sig = _sig(paper)
        if sig in seen_sigs:
            continue
        seen_sigs.add(sig)
        if paper.get("news_only"):
            if news_count >= max_news:
                continue
            news_count += 1
        headlines.append(paper)

    stretch: list[dict] = []
    for paper in stretch_pool:
        if len(stretch) >= stretch_n:
            break
        if paper["id"] in deep_ids or any(paper["id"] == h["id"] for h in headlines):
            continue
        if (paper.get("novelty") or 1.0) < 0.55:
            continue
        stretch.append(paper)
        deep_ids.add(paper["id"])

    for i, paper in enumerate(deep):
        paper["tier"] = "deep"
        paper["rank"] = i + 1
    for paper in headlines:
        paper["tier"] = "headline"
    for paper in stretch:
        paper["tier"] = "stretch"
    return deep, headlines, stretch

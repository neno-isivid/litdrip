from __future__ import annotations

import os
import time
from datetime import date
from typing import Iterable

import feedparser
import httpx

from .util import (
    abstract_from_inverted,
    clean_title,
    cut,
    log,
    strip_html,
    title_key,
)

MAX_REDIRECTS = 5

OPENALEX = "https://api.openalex.org/works"
ARXIV = "https://export.arxiv.org/api/query"
SELECT = (
    "id,doi,display_name,publication_date,abstract_inverted_index,authorships,"
    "primary_location,best_oa_location,open_access,type,cited_by_count,primary_topic"
)


def _client(settings) -> httpx.Client:
    return httpx.Client(
        timeout=settings.get("http_timeout_seconds", 40),
        headers={"User-Agent": settings.get("user_agent", "litdrip/0.1")},
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
    )


def _openalex(client: httpx.Client, settings, params: dict) -> list[dict]:
    params = dict(params)
    params["per-page"] = params.get("per-page", 100)
    key = settings.get("openalex_api_key") or os.environ.get("OPENALEX_API_KEY") or ""
    if key:
        params["api_key"] = key
    email = settings.get("contact_email") or ""
    if email:
        params["mailto"] = email
    for attempt in range(3):
        try:
            r = client.get(OPENALEX, params=params)
            if r.status_code == 429:
                time.sleep(2 + attempt * 3)
                continue
            r.raise_for_status()
            payload = r.json()
            if isinstance(payload, dict) and payload.get("error"):
                log.warning("openalex error: %s", payload.get("message"))
                return []
            return payload.get("results") or []
        except Exception as exc:
            log.warning("openalex request failed (attempt %s): %s", attempt + 1, exc)
            time.sleep(1 + attempt * 2)
    return []


def _short_id(openalex_url: str) -> str:
    return (openalex_url or "").rstrip("/").split("/")[-1]


def normalize_openalex(item: dict, journal_map: dict[str, dict]) -> dict | None:
    title = clean_title(item.get("display_name") or "")
    if not title:
        return None
    doi = (item.get("doi") or "").replace("https://doi.org/", "").lower()
    short = _short_id(item.get("id", ""))
    pid = f"doi:{doi}" if doi else f"openalex:{short}"
    loc = item.get("primary_location") or {}
    source = loc.get("source") or {}
    issns = [str(i) for i in (source.get("issn") or []) if i]
    journal = journal_map.get(next((i for i in issns if i in journal_map), ""), {})
    authorships = item.get("authorships") or []
    authors = [a.get("author", {}).get("display_name") or "" for a in authorships]
    author_ids = [_short_id(a.get("author", {}).get("id", "")) for a in authorships]
    oa = item.get("open_access") or {}
    best = item.get("best_oa_location") or {}
    pdf = best.get("pdf_url") or loc.get("pdf_url") or ""
    if pdf and not pdf.lower().endswith(".pdf") and "pdf" not in pdf.lower():
        pdf = best.get("pdf_url") or ""
    return {
        "id": pid,
        "title": title,
        "title_key": title_key(title),
        "abstract": abstract_from_inverted(item.get("abstract_inverted_index")) or "",
        "doi": doi,
        "arxiv_id": None,
        "authors": [a for a in authors if a],
        "author_ids": [a for a in author_ids if a],
        "journal": source.get("display_name") or "",
        "journal_short": journal.get("short") or "",
        "published": item.get("publication_date") or "",
        "url": loc.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else ""),
        "pdf_url": pdf,
        "is_oa": bool(oa.get("is_oa")),
        "sources": "openalex",
        "type": item.get("type") or "",
        "cited_by": item.get("cited_by_count") or 0,
        "openalex_topic": (item.get("primary_topic") or {}).get("display_name") or "",
        "journal_works": int(source.get("works_count") or 0),
        "trusted": bool(journal) or bool(source.get("is_core")) or bool(source.get("is_in_doaj")),
    }


def fetch_openalex(client, settings, journal_ids: list[str], author_ids: list[str],
                   searches: list[str], start: str) -> list[dict]:
    results: list[dict] = []
    seen: set[str] = set()

    def take(items):
        for item in items:
            pid = (item.get("id") or "") + (item.get("doi") or "")
            if pid in seen:
                continue
            seen.add(pid)
            results.append(item)

    if journal_ids:
        take(_openalex(client, settings, {
            "filter": f"primary_location.source.issn:{'|'.join(journal_ids)},"
                      f"from_publication_date:{start}",
            "sort": "publication_date:desc",
            "per-page": 200,
        }))

    if author_ids:
        take(_openalex(client, settings, {
            "filter": f"authorships.author.id:{'|'.join(author_ids)},"
                      f"from_publication_date:{start}",
            "sort": "publication_date:desc",
            "per-page": 100,
        }))

    for query in searches:
        take(_openalex(client, settings, {
            "filter": f"title_and_abstract.search:{query},from_publication_date:{start}",
            "per-page": 25,
        }))
    return results


def fetch_arxiv(client, settings, queries: Iterable[str], start: date, end: date) -> list[dict]:
    out: list[dict] = []
    for query in queries:
        if not query:
            continue
        params = {
            "search_query": query,
            "start": 0,
            "max_results": 40,
            "sortBy": "submittedDate",
            "sortOrder": "descending",
        }
        try:
            r = client.get(ARXIV, params=params)
            r.raise_for_status()
        except Exception as exc:
            log.warning("arxiv query failed (%s): %s", query, exc)
            continue
        feed = feedparser.parse(r.text)
        for entry in feed.entries:
            published = (entry.get("published") or "")[:10]
            if not published or not (start.isoformat() <= published <= end.isoformat()):
                continue
            raw_id = entry.get("id") or ""
            arxiv_id = raw_id.split("/abs/")[-1]
            base_id = arxiv_id.split("v")[0]
            title = clean_title(entry.get("title") or "")
            if not title:
                continue
            abstract = strip_html(entry.get("summary") or "")
            authors = [a.get("name") or "" for a in entry.get("authors") or []]
            cats = [t.get("term") for t in entry.get("tags") or [] if t.get("term")]
            doi = (entry.get("arxiv_doi") or "").lower()
            out.append({
                "id": f"arxiv:{base_id}",
                "title": title,
                "title_key": title_key(title),
                "abstract": abstract,
                "doi": doi,
                "arxiv_id": base_id,
                "authors": [a for a in authors if a],
                "author_ids": [],
                "journal": "arXiv " + (cats[0] if cats else ""),
                "journal_short": "arXiv",
                "published": published,
                "url": f"https://arxiv.org/abs/{base_id}",
                "pdf_url": f"https://arxiv.org/pdf/{base_id}",
                "is_oa": True,
                "sources": "arxiv",
                "type": "preprint",
                "cited_by": 0,
                "openalex_topic": "",
                "journal_works": 0,
                "trusted": True,
            })
    return out


def fetch_rss(client, settings, feeds: list[dict], start: date, end: date) -> list[dict]:
    out: list[dict] = []
    for feed_cfg in feeds:
        url = feed_cfg.get("rss")
        if not url:
            continue
        try:
            r = client.get(url)
            r.raise_for_status()
            parsed = feedparser.parse(r.content)
        except Exception as exc:
            log.warning("rss failed (%s): %s", url, exc)
            continue
        for entry in parsed.entries:
            published = ""
            if entry.get("published_parsed"):
                published = date(*entry.published_parsed[:3]).isoformat()
            elif entry.get("updated_parsed"):
                published = date(*entry.updated_parsed[:3]).isoformat()
            if not published or not (start.isoformat() <= published <= end.isoformat()):
                continue
            title = clean_title(entry.get("title") or "")
            if not title:
                continue
            link = entry.get("link") or ""
            description = strip_html(entry.get("description") or entry.get("summary") or "")
            out.append({
                "id": f"rss:{title_key(title)}",
                "title": title,
                "title_key": title_key(title),
                "abstract": cut(description, 2000),
                "doi": "",
                "arxiv_id": None,
                "authors": [],
                "author_ids": [],
                "journal": feed_cfg.get("name") or "",
                "journal_short": feed_cfg.get("short") or "",
                "published": published,
                "url": link,
                "pdf_url": "",
                "is_oa": bool(feed_cfg.get("oa")),
                "sources": "rss",
                "type": "article",
                "cited_by": 0,
                "openalex_topic": "",
                "journal_works": 0,
                "trusted": True,
            })
    return out

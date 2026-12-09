from __future__ import annotations

import io

import httpx

from .util import cut, log, strip_html

MIN_USEFUL = 2500


def _pdf_text(content: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        chunks = []
        for page in reader.pages[:40]:
            chunks.append(page.extract_text() or "")
        return "\n".join(chunks)
    except Exception as exc:
        log.debug("pdf parse failed: %s", exc)
        return ""


def _html_text(content: bytes) -> str:
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(content, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer", "form", "aside", "figure"]):
            tag.decompose()
        node = (
            soup.find("article")
            or soup.find("main")
            or soup.find(id="body")
            or soup.find(class_="article-body")
            or soup.body
        )
        if node is None:
            return ""
        paragraphs = [p.get_text(" ", strip=True) for p in node.find_all(["p", "h1", "h2", "h3", "li"])]
        text = "\n".join(p for p in paragraphs if len(p) > 40)
        return text or node.get_text(" ", strip=True)
    except Exception as exc:
        log.debug("html parse failed: %s", exc)
        return ""


def fetch_fulltext(paper: dict, settings, client: httpx.Client) -> tuple[str, str]:
    """Return (text, source_kind) where source_kind is fulltext|abstract."""
    if not settings.get("fulltext", True):
        return "", "abstract"
    max_chars = int(settings.get("fulltext_max_chars", 50000))
    url = (paper.get("url") or "").strip()
    pdf = (paper.get("pdf_url") or "").strip()
    is_oa = bool(paper.get("is_oa"))
    host = ""
    try:
        host = httpx.URL(url or pdf).host or ""
    except Exception:
        pass

    candidates: list[tuple[str, str]] = []
    if pdf:
        candidates.append((pdf, "pdf"))
    if is_oa and url and "pdf" not in url.lower():
        candidates.append((url, "html"))

    for target, kind in candidates:
        try:
            resp = client.get(target, timeout=90)
            resp.raise_for_status()
        except Exception as exc:
            log.debug("fulltext fetch failed %s: %s", target, exc)
            continue
        ctype = resp.headers.get("content-type", "")
        if kind == "pdf" or "pdf" in ctype or target.lower().endswith(".pdf"):
            text = _pdf_text(resp.content)
        else:
            text = _html_text(resp.content)
        text = strip_html(text) if kind == "html" else text
        text = text.replace("\x00", " ")
        if len(text) >= MIN_USEFUL:
            log.info("full text %s chars from %s", len(text), host or target)
            return cut(text, max_chars), "fulltext"
    return "", "abstract"

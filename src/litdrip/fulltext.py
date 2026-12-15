from __future__ import annotations

import io
import ipaddress
import socket
from urllib.parse import urlparse

import httpx

from .util import cut, log, strip_html

MIN_USEFUL = 2500
MAX_BYTES = 20 * 1024 * 1024
MAX_REDIRECTS = 5
BLOCKED_SUFFIXES = (".local", ".internal", ".localhost", ".home.arpa")


def safe_url(url: str) -> bool:
    """Only public http(s) destinations: paper metadata comes from feeds we do not control."""
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith(BLOCKED_SUFFIXES):
        return False
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, parsed.port or 443)}
    except OSError:
        return False
    if not addresses:
        return False
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address.split("%")[0])
        except ValueError:
            return False
        if not ip.is_global or ip.is_multicast:
            return False
    return True


def _download(client: httpx.Client, url: str) -> tuple[bytes, str] | None:
    if not safe_url(url):
        log.warning("refusing to fetch a non-public url: %s", url[:120])
        return None
    try:
        with client.stream("GET", url, timeout=90) as resp:
            resp.raise_for_status()
            if not safe_url(str(resp.url)):
                log.warning("redirect landed on a non-public url: %s", str(resp.url)[:120])
                return None
            declared = int(resp.headers.get("content-length") or 0)
            if declared > MAX_BYTES:
                log.warning("refusing %s bytes from %s", declared, url[:100])
                return None
            ctype = resp.headers.get("content-type", "")
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes():
                total += len(chunk)
                if total > MAX_BYTES:
                    log.warning("download exceeded %s bytes, truncated: %s", MAX_BYTES, url[:100])
                    return None
                chunks.append(chunk)
            return b"".join(chunks), ctype
    except Exception as exc:
        log.debug("fulltext fetch failed %s: %s", url, exc)
        return None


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
    is_oa = bool(paper.get("is_oa"))
    if not is_oa:
        # a primary-location PDF can be paywalled; only open access text is ever requested
        return "", "abstract"
    max_chars = int(settings.get("fulltext_max_chars", 50000))
    url = (paper.get("url") or "").strip()
    pdf = (paper.get("pdf_url") or "").strip()
    host = ""
    try:
        host = httpx.URL(url or pdf).host or ""
    except Exception:
        pass

    candidates: list[tuple[str, str]] = []
    if pdf:
        candidates.append((pdf, "pdf"))
    if url and "pdf" not in url.lower():
        candidates.append((url, "html"))

    for target, kind in candidates:
        downloaded = _download(client, target)
        if downloaded is None:
            continue
        content, ctype = downloaded
        if kind == "pdf" or target.lower().endswith(".pdf") or "pdf" in ctype:
            text = _pdf_text(content)
        else:
            text = _html_text(content)
        text = strip_html(text) if kind == "html" else text
        text = text.replace("\x00", " ")
        if len(text) >= MIN_USEFUL:
            log.info("full text %s chars from %s", len(text), host or target)
            return cut(text, max_chars), "fulltext"
    return "", "abstract"

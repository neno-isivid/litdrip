from __future__ import annotations

import re
from pathlib import Path

from .db import clear_rating, upsert_rating
from .util import log

MARKER = re.compile(r"<!--\s*litdrip:(\S+?)\s*-->")
TICK = re.compile(r"\[[xX]\]\s*(\d)")


def _axis(segment: str) -> int | None:
    if "[" in segment:
        ticks = [int(n) for n in TICK.findall(segment)]
        return max(ticks) if ticks else None
    # no boxes at all: tolerate a hand-typed "Relevance 4"
    typed = re.search(r"(?<!\d)([1-5])(?!\d)", segment.replace("Relevance", "").replace("Interest", ""))
    return int(typed.group(1)) if typed else None


def _axes(block: str) -> tuple[int | None, int | None]:
    lines = [
        line for line in block.splitlines()
        if "Relevance" in line and "Interest" in line and ("[ ]" in line or "[x]" in line.lower())
    ]
    if not lines:
        return None, None
    line = lines[-1]
    relevance_part, _, interest_part = line.partition("Interest")
    return _axis(relevance_part), _axis(interest_part)


def parse_file(path: Path) -> list[tuple[str, int | None, int | None]]:
    text = ""
    for attempt in range(3):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
            break
        except OSError as exc:
            if attempt == 2:
                raise
            import time

            time.sleep(0.5 * (attempt + 1))
    parts = MARKER.split(text)
    out: list[tuple[str, int | None, int | None]] = []
    for i in range(1, len(parts) - 1, 2):
        pid = parts[i].strip()
        block = parts[i + 1][:20000]
        relevance, interest = _axes(block)
        out.append((pid, relevance, interest))
    return out


def ingest(conn, directories: list[Path]) -> dict:
    files: set[Path] = set()
    for directory in directories:
        if not directory or not Path(directory).exists():
            continue
        files.update(Path(directory).rglob("*.md"))
    stats = {"files": 0, "rated": 0, "updated": 0, "papers": set()}
    for path in sorted(files):
        try:
            rows = parse_file(path)
        except Exception as exc:
            log.warning("could not parse %s: %s", path, exc)
            continue
        if rows:
            stats["files"] += 1
        for pid, relevance, interest in rows:
            if not relevance and not interest:
                if clear_rating(conn, pid):
                    stats["updated"] += 1
                continue
            changed = upsert_rating(conn, pid, relevance, interest, str(path.name))
            stats["papers"].add(pid)
            stats["rated"] += 1
            stats["updated"] += 1 if changed else 0
    stats["papers"] = len(stats["papers"])
    return stats

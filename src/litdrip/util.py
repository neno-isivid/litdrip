from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parents[2]
DEFAULTS = Path(__file__).parent / "defaults"


def home_dir() -> Path:
    """Everything user-owned lives here, not inside the package."""
    return Path(os.environ.get("LITDRIP_HOME") or (Path.home() / ".litdrip")).expanduser()


HOME = home_dir()
CONFIG_DIR = HOME / "config"
DATA_DIR = HOME / "data"
LOG_DIR = HOME / "logs"


def ensure_home() -> None:
    """Create the home directory and drop in default config on first run."""
    for directory in (CONFIG_DIR, DATA_DIR, LOG_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    for source in DEFAULTS.glob("*"):
        target = CONFIG_DIR / source.name
        if source.is_file() and not target.exists():
            shutil.copy2(source, target)
    local_settings = CONFIG_DIR / "settings.local.yaml"
    if local_settings.exists():
        try:
            os.chmod(local_settings, 0o600)  # holds the API keys
        except OSError:
            pass

log = logging.getLogger("litdrip")


def setup_logging(verbose: bool = False) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    level = logging.DEBUG if verbose else logging.INFO
    fmt = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    logging.basicConfig(level=level, format=fmt, stream=sys.stderr)
    handler = logging.FileHandler(LOG_DIR / "litdrip.log")
    handler.setFormatter(logging.Formatter(fmt))
    handler.setLevel(level)
    logging.getLogger().addHandler(handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def load_yaml(name: str) -> dict:
    path = CONFIG_DIR / name
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


class Settings(dict):
    """Dict with attribute access, so settings.window_days works."""

    def __getattr__(self, item):
        try:
            return self[item]
        except KeyError as exc:  # pragma: no cover - config typo
            raise AttributeError(item) from exc


def settings() -> Settings:
    s = Settings(load_yaml("settings.yaml"))
    local = CONFIG_DIR / "settings.local.yaml"
    if local.exists():
        with local.open(encoding="utf-8") as fh:
            overrides = yaml.safe_load(fh) or {}
        if isinstance(overrides, dict):
            s.update(overrides)
    for key in ("out_dir", "sync_dir"):
        if s.get(key):
            s[key] = str(Path(str(s[key])).expanduser())
    s.setdefault("sync_dir", "")
    s.setdefault("out_dir", "out")
    return s


def topics_config() -> dict:
    cfg = load_yaml("topics.yaml")
    return {"topics": cfg.get("topics") or [], "stretch": cfg.get("stretch") or []}


def journals_config() -> dict:
    cfg = load_yaml("journals.yaml")
    return {"journals": cfg.get("journals") or []}


def authors_config() -> dict:
    cfg = load_yaml("authors.yaml")
    return {"authors": cfg.get("authors") or [], "labs": cfg.get("labs") or []}


def profile_text() -> str:
    path = CONFIG_DIR / "profile.md"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def tz(settings_obj: Settings) -> ZoneInfo:
    try:
        return ZoneInfo(settings_obj.get("timezone") or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def today(settings_obj: Settings) -> date:
    return datetime.now(tz(settings_obj)).date()


def now_iso(settings_obj: Settings) -> str:
    return datetime.now(tz(settings_obj)).replace(microsecond=0).isoformat()


def norm_title(title: str) -> str:
    t = (title or "").lower()
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def title_key(title: str) -> str:
    return hashlib.sha1(norm_title(title).encode("utf-8")).hexdigest()[:16]


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
    )
    return re.sub(r"\s+", " ", text).strip()


def clean_title(title: str) -> str:
    t = strip_html(title)
    t = re.sub(r"\s+", " ", t).strip(" .")
    # arXiv and some feeds wrap lines; collapse double spaces
    return t


def abstract_from_inverted(inv: dict | None) -> str:
    if not inv:
        return ""
    positions: dict[int, str] = {}
    for word, idxs in inv.items():
        for i in idxs or []:
            positions[i] = word
    if not positions:
        return ""
    return " ".join(positions[i] for i in sorted(positions))


def cut(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    head = int(limit * 0.78)
    tail = limit - head - 40
    return text[:head] + "\n\n[...middle of paper omitted...]\n\n" + text[-tail:]


def as_json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def from_json(value: str | None, default=None):
    if not value:
        return default if default is not None else []
    try:
        return json.loads(value)
    except Exception:
        return default if default is not None else []


def date_range_days(days: int, reference: date | None = None) -> tuple[str, str]:
    """Lookback window: days=5 on the 7th means the 2nd through the 7th."""
    ref = reference or date.today()
    start = ref - timedelta(days=max(0, days))
    return start.isoformat(), ref.isoformat()


def title_sig(title: str, words: int = 7) -> str:
    return " ".join(norm_title(title).split()[:words])


def slug(text: str, max_len: int = 60) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:max_len].strip("-") or "paper"


def read_time_words(text: str) -> int:
    return len(re.findall(r"\b\w+\b", text or ""))

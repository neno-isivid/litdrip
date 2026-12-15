from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
import yaml

from .util import DATA_DIR, ROOT, log

ARGV_SAFE = 20000  # Windows caps a command line at 32k characters


def opencode_binary() -> str | None:
    found = shutil.which("opencode")
    if found:
        return found
    names = ["opencode", "opencode.exe", "opencode.cmd"]
    roots = [Path.home() / ".opencode" / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    for root in roots:
        for name in names:
            candidate = root / name
            if candidate.exists():
                return str(candidate)
    return None


def _env() -> dict:
    env = os.environ.copy()
    extra = [str(Path.home() / ".opencode" / "bin"), str(Path.home() / ".local" / "bin"), "/opt/homebrew/bin"]
    env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    return env


def _settings():
    from .util import settings

    return settings()


def provider_name(cfg=None) -> str:
    """opencode, or any OpenAI-compatible endpoint. Auto-detects when unset."""
    cfg = cfg or _settings()
    block = cfg.get("llm") or {}
    chosen = str(block.get("provider") or "auto").lower()
    if chosen in ("opencode", "openai"):
        return chosen
    if opencode_binary():
        return "opencode"
    if block.get("api_key") or os.environ.get("OPENAI_API_KEY"):
        return "openai"
    return "opencode"


def _openai_config(cfg) -> tuple[str, str]:
    block = cfg.get("llm") or {}
    base = str(block.get("base_url") or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1")
    key = str(block.get("api_key") or os.environ.get("OPENAI_API_KEY") or "")
    return base.rstrip("/"), key


LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal")
OPENCODE_ENDPOINT = "the provider opencode routes to (not set by litdrip)"


class ConsentRequired(RuntimeError):
    """Paper text would leave this computer and the user has not confirmed that yet."""


class AuthError(RuntimeError):
    """The endpoint rejected the API key. Retrying cannot help."""


def destination(cfg=None) -> dict:
    """Where the summary requests go, and whether that stays on this computer."""
    cfg = cfg or _settings()
    if provider_name(cfg) == "openai":
        base, _ = _openai_config(cfg)
        return {"provider": "openai", "endpoint": base,
                "local": any(host in base for host in LOCAL_HOSTS)}
    return {"provider": "opencode", "endpoint": OPENCODE_ENDPOINT, "local": False}


def disclosure(dest: dict) -> list[str]:
    if dest["local"]:
        return [f"Summaries go to {dest['endpoint']}, a local endpoint. Nothing leaves this computer."]
    return [
        f"Each summary sends data to {dest['endpoint']}, a third-party service:",
        "  - the title, authors and abstract of the paper",
        "  - the full text, if the article opens without a login (turn off with `fulltext: false`)",
        "  - your profile.md and the titles of papers you recently read",
        "Search queries go to OpenAlex, arXiv and RSS in every case. That is not changed by this.",
        "Full text is kept only if it opens without a login; institutional or licensed access is never used.",
        "Recommended: run a local model (Ollama, LM Studio) or use a provider you trust, set with",
        "`llm.provider: openai` and its base URL in config/settings.local.yaml.",
    ]


def consent_entry(dest: dict) -> dict:
    return {"provider": dest["provider"], "endpoint": dest["endpoint"],
            "accepted_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def consent_recorded(cfg, dest: dict) -> bool:
    record = cfg.get("llm_consent") or {}
    return record.get("provider") == dest["provider"] and record.get("endpoint") == dest["endpoint"]


def require_consent(cfg=None) -> None:
    cfg = cfg or _settings()
    dest = destination(cfg)
    if dest["local"] or consent_recorded(cfg, dest):
        return
    raise ConsentRequired(
        f"Summaries would send paper text to {dest['endpoint']}. "
        "Review that with `litdrip consent`, or point llm.provider at a local endpoint."
    )


def record_consent(cfg=None) -> dict:
    from . import util

    cfg = cfg or _settings()
    dest = destination(cfg)
    path = util.CONFIG_DIR / "settings.local.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    data = dict(data or {})
    data["llm_consent"] = consent_entry(dest)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return data["llm_consent"]


def _run_openai(prompt: str, model: str, fallback: str | None, timeout: int, cfg) -> str:
    base, key = _openai_config(cfg)
    local = any(host in base for host in ("localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal"))
    if not key and not local:
        raise RuntimeError(
            "no API key for the openai provider: set llm.api_key in config/settings.local.yaml "
            "or export OPENAI_API_KEY"
        )
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    body = {
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": 4096,
    }
    for candidate in [m for m in (model, fallback) if m]:
        for attempt in (1, 2):
            try:
                with httpx.Client(timeout=timeout) as client:
                    resp = client.post(f"{base}/chat/completions", headers=headers, json={**body, "model": candidate})
                if resp.status_code == 401:
                    raise AuthError("the model API rejected the key (401); check llm.api_key")
                if resp.status_code >= 400:
                    log.warning("model %s -> HTTP %s: %s", candidate, resp.status_code, resp.text[:160])
                    break
                data = resp.json()
                text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                if text.strip():
                    return text.strip()
                log.warning("model %s returned nothing (try %s)", candidate, attempt)
            except AuthError:
                raise
            except Exception as exc:
                log.warning("model %s failed (try %s): %s", candidate, attempt, str(exc)[:160])
    raise RuntimeError("the model returned nothing; check `litdrip doctor --llm`")


def _prompt_file(prompt: str) -> tuple[str, str]:
    """Windows cannot pass a big prompt as a command line, so hand over a file."""
    directory = DATA_DIR / "prompts"
    directory.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:12]
    path = directory / f"{name}.md"
    path.write_text(prompt, encoding="utf-8")
    instruction = (
        f"Read the file {path.name} in the current directory and carry out the task it describes exactly. "
        "Follow its output format precisely, return only that output, no preamble."
    )
    return instruction, str(path)


def run_llm(prompt: str, model: str, fallback: str | None, timeout: int = 420) -> str:
    cfg = _settings()
    require_consent(cfg)
    if provider_name(cfg) == "openai":
        return _run_openai(prompt, model, fallback, timeout, cfg)

    binary = opencode_binary()
    if not binary:
        raise RuntimeError("opencode CLI not found; the summariser shells out to it")

    def attempt(m: str, force_file: bool = False) -> tuple[str, str]:
        message = prompt
        extra: list[str] = []
        use_file = force_file or (
            (sys.platform == "win32" or os.environ.get("LITDRIP_PROMPT_VIA_FILE")) and len(prompt) > ARGV_SAFE
        )
        if use_file:
            message, path = _prompt_file(prompt)
            extra = ["-f", path]
        if len(message) > 180_000:
            message = message[:180_000]
        cmd = [binary, "run", "--format", "json", "--auto", "-m", m, "--title", "litdrip digest", *extra, message]
        if os.name == "nt" and binary.lower().endswith((".cmd", ".bat")):
            cmd = ["cmd", "/c", *cmd]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout, cwd=str(ROOT), env=_env(),
            )
        except subprocess.TimeoutExpired:
            return "", "timeout"
        text_parts: list[str] = []
        error = ""
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "text":
                part = event.get("part") or {}
                if part.get("text"):
                    text_parts.append(part["text"])
            elif event.get("type") == "error":
                error = json.dumps(event)[:400]
        if not text_parts and (proc.stderr or "").strip():
            error = (error + " " + proc.stderr.strip())[:400]
        return "\n".join(text_parts).strip(), error

    for candidate in (model, fallback):
        if not candidate:
            continue
        for try_no in (1, 2):
            text, error = attempt(candidate)
            if text:
                return text
            log.warning("model %s failed (try %s): %s", candidate, try_no, (error or "empty")[:160])
            if "timeout" not in error:
                break
        if candidate == model and fallback and fallback != model:
            log.info("falling back to %s", fallback)
    raise RuntimeError("LLM returned nothing")

import json
import sys

import httpx
import pytest
import yaml

from litdrip import llm, util
from litdrip.llm import ConsentRequired

RealClient = httpx.Client


def remote(provider="openai", base="https://api.example.com/v1"):
    return {"llm": {"provider": provider, "base_url": base, "api_key": "k"}}


def test_local_endpoint_needs_no_consent():
    dest = llm.destination({"llm": {"provider": "openai", "base_url": "http://localhost:11434/v1"}})
    assert dest["local"] is True
    llm.require_consent({"llm": {"provider": "openai", "base_url": "http://localhost:11434/v1"}})


def test_hosted_endpoint_requires_consent():
    with pytest.raises(ConsentRequired, match="api.example.com"):
        llm.require_consent(remote())


def test_opencode_requires_consent():
    with pytest.raises(ConsentRequired, match="opencode"):
        llm.require_consent({"llm": {"provider": "opencode"}})


def test_recorded_consent_is_bound_to_provider_and_endpoint():
    cfg = remote()
    cfg["llm_consent"] = llm.consent_entry(llm.destination(cfg))
    llm.require_consent(cfg)
    other = remote(base="https://other.example.com/v1")
    other["llm_consent"] = cfg["llm_consent"]
    with pytest.raises(ConsentRequired):
        llm.require_consent(other)


def test_run_llm_refuses_before_any_network_call(monkeypatch):
    monkeypatch.setattr(llm, "_settings", lambda: {"llm": {"provider": "opencode"}})
    monkeypatch.setattr(llm, "opencode_binary", lambda: pytest.fail("binary must not run without consent"))
    with pytest.raises(ConsentRequired):
        llm.run_llm("hello", "m", None)


def test_record_consent_writes_private_local_file(home, monkeypatch):
    monkeypatch.setattr(llm, "_settings", lambda: {"llm": {"provider": "opencode"}})
    entry = llm.record_consent({"llm": {"provider": "opencode"}})
    path = util.CONFIG_DIR / "settings.local.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["llm_consent"]["provider"] == "opencode"
    assert data["llm_consent"]["accepted_at"] == entry["accepted_at"]
    if sys.platform != "win32":  # POSIX modes do not apply on Windows
        assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_openai_call_returns_text(monkeypatch):
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        seen["model"] = json.loads(request.content)["model"]
        return httpx.Response(200, json={"choices": [{"message": {"content": " Hello "}}]})

    monkeypatch.setattr(llm.httpx, "Client", lambda timeout=None: RealClient(
        transport=httpx.MockTransport(handler), timeout=timeout))
    cfg = {"llm": {"provider": "openai", "base_url": "http://localhost:11434/v1"}}
    monkeypatch.setattr(llm, "_settings", lambda: cfg)
    assert llm.run_llm("hi", "local-model", None) == "Hello"
    assert seen["model"] == "local-model"
    assert seen["auth"] is None


def unauthorised(request):
    return httpx.Response(401, text="no")


def test_unauthorised_key_is_reported_clearly(monkeypatch):
    monkeypatch.setattr(llm.httpx, "Client", lambda timeout=None: RealClient(
        transport=httpx.MockTransport(unauthorised), timeout=timeout))
    cfg = remote()
    cfg["llm_consent"] = llm.consent_entry(llm.destination(cfg))
    monkeypatch.setattr(llm, "_settings", lambda: cfg)
    with pytest.raises(RuntimeError, match="rejected the key"):
        llm.run_llm("hi", "m", None)

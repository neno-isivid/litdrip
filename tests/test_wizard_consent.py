from argparse import Namespace

import yaml

from litdrip import wizard


def answers(tmp_path, **extra):
    data = {
        "field": "Hydrology", "keywords": "streamflow", "sync_dir": str(tmp_path / "sync"),
        "timezone": "UTC", "summary_depth": "medium", "openalex_api_key": "",
        "journals": [{"name": "HESS", "issn": ["1027-5606"], "short": "HESS", "weight": 1.0}],
        "authors": [], **extra,
    }
    path = tmp_path / "answers.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def run(tmp_path, monkeypatch, **extra):
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    monkeypatch.setattr(wizard, "CONFIG_DIR", config)
    path = answers(tmp_path, **extra)
    return wizard.run_setup(Namespace(answers=str(path), force=True, add=False, skip_preview=True))


def local(tmp_path):
    return yaml.safe_load((tmp_path / "config" / "settings.local.yaml").read_text())


def test_hosted_provider_without_confirmation_is_switched_off(home, tmp_path, monkeypatch):
    assert run(tmp_path, monkeypatch, provider="opencode") == 0
    data = local(tmp_path)
    assert "llm_consent" not in data
    assert "llm" not in data


def test_hosted_provider_with_confirmation_records_it(home, tmp_path, monkeypatch):
    assert run(tmp_path, monkeypatch, provider="opencode", consent=True) == 0
    data = local(tmp_path)
    assert data["llm_consent"]["provider"] == "opencode"
    assert data["llm"]["provider"] == "opencode"


def test_local_endpoint_needs_no_confirmation(home, tmp_path, monkeypatch):
    assert run(tmp_path, monkeypatch, provider="openai", base_url="http://localhost:11434/v1",
               model="llama3", api_key="") == 0
    data = local(tmp_path)
    assert "llm_consent" not in data
    assert data["llm"]["base_url"] == "http://localhost:11434/v1"

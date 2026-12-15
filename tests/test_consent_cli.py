import yaml

from litdrip import llm, util
from litdrip.cli import main


def write_settings(home, provider="opencode"):
    (util.CONFIG_DIR / "settings.yaml").write_text(yaml.safe_dump({"llm": {"provider": provider}}))


def test_consent_yes_records_for_hosted_provider(home, monkeypatch):
    write_settings(home)
    monkeypatch.setattr(llm, "_settings", lambda: yaml.safe_load(
        (util.CONFIG_DIR / "settings.yaml").read_text()))
    assert main(["consent", "--yes"]) == 0
    data = yaml.safe_load((util.CONFIG_DIR / "settings.local.yaml").read_text())
    assert data["llm_consent"]["provider"] == "opencode"


def test_consent_without_yes_and_no_terminal_records_nothing(home, monkeypatch):
    write_settings(home)
    monkeypatch.setattr(llm, "_settings", lambda: yaml.safe_load(
        (util.CONFIG_DIR / "settings.yaml").read_text()))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert main(["consent"]) == 1
    assert not (util.CONFIG_DIR / "settings.local.yaml").exists()


def test_local_provider_needs_no_confirmation(home, monkeypatch, capsys):
    (util.CONFIG_DIR / "settings.yaml").write_text(yaml.safe_dump({"llm": {
        "provider": "openai", "base_url": "http://localhost:11434/v1"}}))
    monkeypatch.setattr(llm, "_settings", lambda: yaml.safe_load(
        (util.CONFIG_DIR / "settings.yaml").read_text()))
    assert main(["consent"]) == 0
    assert "Nothing leaves this computer" in capsys.readouterr().out
    assert not (util.CONFIG_DIR / "settings.local.yaml").exists()


def test_main_turns_missing_consent_into_a_message(home, monkeypatch, capsys):
    write_settings(home)
    monkeypatch.setattr(llm, "_settings", lambda: yaml.safe_load(
        (util.CONFIG_DIR / "settings.yaml").read_text()))
    monkeypatch.setattr("litdrip.cli.settings", lambda: yaml.safe_load(
        (util.CONFIG_DIR / "settings.yaml").read_text()))
    monkeypatch.setattr("litdrip.cli.db.connect", lambda *a, **k: None)
    monkeypatch.setattr("litdrip.cli.fetch_sources", lambda *a, **k: {})
    assert main(["resummarize"]) == 2
    assert "litdrip consent" in capsys.readouterr().out

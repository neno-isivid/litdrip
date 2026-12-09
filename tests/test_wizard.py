import yaml

from litdrip import wizard


def write_base(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "topics.yaml").write_text(yaml.safe_dump({
        "topics": [{"id": "main", "label": "Hydrology", "weight": 1.1,
                    "keywords": ["streamflow"], "openalex": ["streamflow"], "arxiv": []}],
        "stretch": [],
    }))
    (cfg / "journals.yaml").write_text(yaml.safe_dump({
        "journals": [{"name": "HESS", "issn": ["1027-5606"], "short": "HESS", "weight": 1.0}]
    }))
    (cfg / "authors.yaml").write_text(yaml.safe_dump({"authors": [], "labs": []}))
    return cfg


def test_adds_without_duplicating(tmp_path, monkeypatch):
    cfg = write_base(tmp_path)
    monkeypatch.setattr(wizard, "CONFIG_DIR", cfg)
    added = wizard.extend_interests(
        ["streamflow", "LSTM"],
        [{"name": "HESS", "issn": ["1027-5606"]},
         {"name": "Water Resources Research", "issn": ["0043-1397"]}],
        [{"name": "Jane Doe", "openalex_id": "A1"}],
    )
    assert added["keywords"] == ["LSTM"]
    assert added["journals"] == ["Water Resources Research"]
    assert added["authors"] == ["Jane Doe"]
    topics = yaml.safe_load((cfg / "topics.yaml").read_text())
    assert topics["topics"][0]["keywords"] == ["streamflow", "LSTM"]
    journals = yaml.safe_load((cfg / "journals.yaml").read_text())
    assert len(journals["journals"]) == 2


def test_second_run_adds_nothing(tmp_path, monkeypatch):
    cfg = write_base(tmp_path)
    monkeypatch.setattr(wizard, "CONFIG_DIR", cfg)
    wizard.extend_interests(["LSTM"], [], [])
    again = wizard.extend_interests(["LSTM"], [], [])
    assert again == {"keywords": [], "journals": [], "authors": []}

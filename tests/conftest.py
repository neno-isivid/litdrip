import os
import tempfile

# point everything at a throwaway home before litdrip computes its paths
os.environ.setdefault("LITDRIP_HOME", tempfile.mkdtemp(prefix="litdrip-tests-"))

import pytest


@pytest.fixture
def home(tmp_path, monkeypatch):
    from litdrip import util

    monkeypatch.setattr(util, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(util, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(util, "LOG_DIR", tmp_path / "logs")
    (tmp_path / "config").mkdir()
    return tmp_path


@pytest.fixture
def conn(tmp_path):
    from litdrip import db

    return db.connect(tmp_path / "test.db")

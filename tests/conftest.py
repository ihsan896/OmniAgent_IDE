"""Shared pytest fixtures isolating OMNIAGENT_DATA_DIR & offscreen Qt."""

import os
import sys
from pathlib import Path

import pytest

# Ensure repo root is importable
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


@pytest.fixture
def isolated_data_dir(tmp_path, monkeypatch):
    """Creates an isolated runtime data directory for a test."""
    data_dir = tmp_path / "omni_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("OMNIAGENT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("OMNIAGENT_DISABLE_KEYRING", "1")
    return data_dir


@pytest.fixture(scope="session")
def qapp():
    """Provides a single offscreen QApplication across Qt smoke tests."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app

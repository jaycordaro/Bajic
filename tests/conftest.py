import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(scope="session")
def app():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def own_settings(monkeypatch, tmp_path):
    """Keep the tests away from what the user chose."""
    from PyQt6.QtCore import QSettings

    import theme
    monkeypatch.setattr(theme, "settings",
                        lambda: QSettings(str(tmp_path / "bajic.ini"), QSettings.Format.IniFormat))

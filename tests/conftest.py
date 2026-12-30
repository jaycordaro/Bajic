import json
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(scope="session")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def own_settings(monkeypatch, tmp_path):
    """Keep the tests away from what the user chose."""
    from PySide6.QtCore import QSettings

    import theme
    monkeypatch.setattr(theme, "settings",
                        lambda: QSettings(str(tmp_path / "bajic.ini"), QSettings.Format.IniFormat))


@pytest.fixture
def native(tmp_path_factory, monkeypatch):
    """Yosys, which writes places as a native build does."""
    import yosys_link
    real = yosys_link.programs()[0]              # the name tells Bajic that it is the Python build
    script = tmp_path_factory.mktemp("bin") / ("yowasp-yosys" if "yowasp" in " ".join(real) else "yosys")
    script.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).with_name("native_yosys.py")}" "$@"\n')
    script.chmod(0o755)
    monkeypatch.setenv("REAL_YOSYS", json.dumps(real))
    monkeypatch.setenv("YOSYS", str(script))

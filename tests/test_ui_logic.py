"""Lógica da tela (app.js) testada no Node, sem navegador: arrastar e soltar, Desfazer, importação e payload."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_ui_logic():
    node = shutil.which("node")
    if not node:
        pytest.skip("node não instalado")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "ui_logic.js"), str(ROOT / "app" / "static" / "app.js")],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().startswith("ok ")

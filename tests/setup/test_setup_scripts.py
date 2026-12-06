"""Plugin setup scripts (scripts/bootstrap.py, scripts/launch.py, scripts/product.py): the cheap checks the launcher
relies on before every command. The full setup (downloads) is proven by hand, not here."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import bootstrap as B  # noqa: E402
import product as P  # noqa: E402


@pytest.fixture()
def empty_home(tmp_path, monkeypatch):
    home = tmp_path / "home with space İ"
    monkeypatch.setenv(P.env("HOME"), str(home))
    return home


def test_home_follows_the_setting(empty_home):
    assert P.home() == empty_home
    assert B.venv_dir() == empty_home / "venv"
    assert B.config_path() == empty_home / "config.json"


def test_nothing_installed_in_an_empty_home(empty_home):
    assert B.is_installed({}) is False
    assert B.load_config() == {}


def test_fingerprint_depends_on_extras_and_is_stable():
    a = B.engine_fingerprint(["ocr", "loudness"])
    assert a == B.engine_fingerprint(["loudness", "ocr"])
    assert a != B.engine_fingerprint(["loudness"])
    assert len(a) == 16


def test_hyperframes_wanted_is_the_pinned_version():
    pinned = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["dependencies"]["hyperframes"]
    assert B.hyperframes_wanted() == pinned == "0.10.10"


def test_config_round_trip(empty_home):
    B.save_config({"env": {P.env("LIBRARY"): "x"}, "ready": True})
    assert B.load_config()["env"][P.env("LIBRARY")] == "x"


def test_child_env_drops_a_foreign_venv_and_user_settings_win(monkeypatch):
    monkeypatch.setenv("VIRTUAL_ENV", "/some/other/venv")
    monkeypatch.setenv(P.env("LIBRARY"), "mine")
    env = B.child_env({"env": {P.env("LIBRARY"): "config", P.env("WHISPER_DEVICE"): "cpu"}})
    assert "VIRTUAL_ENV" not in env
    assert env[P.env("LIBRARY")] == "mine"
    assert env[P.env("WHISPER_DEVICE")] == "cpu"


def test_launcher_says_not_set_up_and_exits_3(empty_home):
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "launch.py"), "doctor"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=B.child_env())
    assert r.returncode == 3
    assert "setup" in r.stderr


def test_where_reports_paths_without_installing(empty_home):
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "launch.py"), "where"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=B.child_env())
    info = json.loads(r.stdout)
    assert r.returncode == 1 and info["installed"] is False
    assert Path(info["home"]) == empty_home and not empty_home.exists()

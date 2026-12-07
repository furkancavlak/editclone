"""Plugin setup scripts (scripts/bootstrap.py, scripts/launch.py, scripts/product.py): the cheap checks the launcher
relies on before every command. The full setup (downloads) is proven by hand, not here."""
from __future__ import annotations

import json
import hashlib
import shutil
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
    monkeypatch.delenv(P.legacy_env("HOME"), raising=False)
    monkeypatch.setenv(P.env("HOME"), str(home))
    return home


def test_first_names_settings_and_folders_still_count(tmp_path, monkeypatch):
    """A computer set up under the first name keeps its environment, library and settings; nothing is moved."""
    for name in ("HOME", "LIBRARY"):
        monkeypatch.delenv(P.env(name), raising=False)
        monkeypatch.delenv(P.legacy_env(name), raising=False)
    user = tmp_path / "user"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user))
    assert P.home() == user / P.HOME_DIR and P.library_default() == user / P.LIBRARY_DIR
    (user / P.LEGACY_HOME_DIR).mkdir(parents=True)
    (user / P.LEGACY_LIBRARY_DIR).mkdir()
    assert P.home() == user / P.LEGACY_HOME_DIR and P.library_default() == user / P.LEGACY_LIBRARY_DIR
    (user / P.HOME_DIR).mkdir()
    assert P.home() == user / P.HOME_DIR
    monkeypatch.setenv(P.legacy_env("HOME"), str(tmp_path / "old setting"))
    assert P.home() == tmp_path / "old setting"
    monkeypatch.setenv(P.env("HOME"), str(tmp_path / "new setting"))
    assert P.home() == tmp_path / "new setting"
    cfg_env = P.adopt_legacy_settings({P.legacy_env("NODE"): "old node", P.legacy_env("FFMPEG"): "old ff", P.env("FFMPEG"): "new ff"})
    assert cfg_env[P.env("NODE")] == "old node" and cfg_env[P.env("FFMPEG")] == "new ff"
    assert cfg_env[P.legacy_env("NODE")] == "old node"     # old keys stay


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


def test_matte_models_are_verified_and_notice_is_copied(empty_home, monkeypatch):
    data = b"model bytes"
    info = {"file": "test.onnx", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "url": "https://invalid.example/test.onnx", "license": "Apache-2.0", "source": "test"}
    target = empty_home / "models" / "matte" / info["file"]
    target.parent.mkdir(parents=True)
    target.write_bytes(data)
    monkeypatch.setattr(B, "_matte_manifest", lambda: {"models": {"modnet": info, "mediapipe": info}})
    monkeypatch.setattr(B.shutil, "disk_usage", lambda _path: type("D", (), {"free": 1_000_000_000})())
    cfg = {}
    B.step_matte(cfg, "modnet", ["matte"])
    assert B._valid_pinned_file(target, info)
    assert (target.parent / "NOTICE.txt").read_text(encoding="utf-8").startswith("Person-matting model notice")
    assert cfg["env"][P.env("MATTE_MODELS")] == str(target.parent)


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


# ---------------------------------------------------------------- plain install: the skill copy (INSTALL.md)

@pytest.fixture()
def claude_home(tmp_path, monkeypatch, empty_home):
    d = tmp_path / "claude config İ"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(d))
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    return d


def test_plugin_folder_is_told_apart_from_a_clone(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    assert B.running_as_plugin(tmp_path / ".claude" / "plugins" / "cache" / "editclone" / "editclone" / "28a72a7") is True
    assert B.running_as_plugin(tmp_path / "editclone") is False
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(tmp_path / "editclone"))
    assert B.running_as_plugin(tmp_path / "editclone") is True


def test_skill_name_comes_from_the_frontmatter():
    assert B.skill_name() == "editclone"


def test_skill_copy_carries_the_full_engine_command(claude_home):
    cfg: dict = {}
    B.step_skill(cfg, force=False)
    target = claude_home / "skills" / B.skill_name()
    assert cfg["skill"]["dir"] == str(target) and B.skill_current(cfg)
    skill = (target / "SKILL.md").read_text(encoding="utf-8")
    lines = B.launchers()
    assert lines["bash"] in skill and (B.ROOT / "bin" / lines["name"]).is_file()
    assert "NOT on the PATH" in skill and "Installed as a Claude Code plugin" not in skill
    for md in target.rglob("*.md"):
        text = md.read_text(encoding="utf-8")
        assert "${CLAUDE_PLUGIN_ROOT}" not in text and "${CLAUDE_SKILL_DIR}" not in text, md.name
    assert B.ROOT.as_posix() + "/docs/contracts.md" in skill
    note = (target / B.ENGINE_NOTE).read_text(encoding="utf-8")
    assert note.startswith(B.ENGINE_MARK) and "fingerprint: %s" % cfg["skill"]["fp"] in note
    assert (target / "models.json").is_file() and (target / "references" / "watcher.md").is_file()
    # the repository's own skill keeps the plugin wording
    assert "Installed as a Claude Code plugin" in (B.ROOT / "skill" / "SKILL.md").read_text(encoding="utf-8")


def test_skill_copy_is_idempotent_and_replaced_when_stale(claude_home):
    cfg: dict = {}
    B.step_skill(cfg, force=False)
    target = Path(cfg["skill"]["dir"])
    (target / "stale.txt").write_text("left from an older version", encoding="utf-8")
    B.step_skill(cfg, force=False)                   # same skill: nothing copied
    assert (target / "stale.txt").is_file()
    cfg["skill"]["fp"] = "0" * 16                   # what a `git pull` that changed skill/ looks like to the launcher
    assert B.skill_current(cfg) is False
    B.step_skill(cfg, force=True)
    assert not (target / "stale.txt").exists() and B.skill_current(cfg)
    assert sorted(p.name for p in target.parent.iterdir()) == [target.name]   # no staging folders left


def test_skill_copy_never_replaces_a_foreign_skill(claude_home):
    target = claude_home / "skills" / B.skill_name()
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("someone else's skill", encoding="utf-8")
    with pytest.raises(B.StepError):
        B.step_skill({}, force=True)
    assert (target / "SKILL.md").read_text(encoding="utf-8") == "someone else's skill"


# ---------------------------------------------------------------- bundles clone with a branch checked out

def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True,
                   capture_output=True)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_bundle_has_a_head_and_clones_with_files(tmp_path, monkeypatch):
    import bundle as G
    repo = tmp_path / "repo İ"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("x", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "one")
    _git(repo, "switch", "-q", "-c", "other")        # HEAD on another branch, like a lane worktree
    monkeypatch.setattr(G, "ROOT", repo)
    old = tmp_path / "old.bundle"
    _git(repo, "bundle", "create", str(old), "main")  # the old way: no HEAD, a plain clone is empty
    assert G.prove(old, "main")[0].startswith("the bundle has no HEAD")
    out = tmp_path / "out dir" / "new.bundle"
    assert G.main([str(out)]) == 0
    assert G.prove(out, "main") == ("", "")
    assert not (tmp_path / "wt").exists()
    assert subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True).stdout.count("\n") == 1

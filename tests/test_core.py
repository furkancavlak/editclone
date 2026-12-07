import json
import shutil

import pytest

from editclone import __version__, cache, cli, paths, proc


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_every_command_has_a_parser_and_a_target():
    parser = cli.build_parser()
    sub = next(a for a in parser._actions if a.dest == "command")
    assert set(sub.choices) == set(cli.COMMANDS) == {
        "doctor", "measure", "card", "plan", "validate", "render", "check", "view", "run",
        "prepare", "frames", "collate", "verify", "library", "apply", "sbs", "voice", "gates", "brief", "matte",
    }


def test_command_not_built_yet_exits_2(monkeypatch, capsys):
    monkeypatch.setitem(cli.COMMANDS, "doctor", ("editclone.not_there_yet", "main"))
    assert cli.main(["doctor"]) == cli.EXIT_USAGE
    assert "not built yet" in capsys.readouterr().err


def test_setting_reads_the_first_name_as_a_fallback(monkeypatch):
    from editclone import paths
    monkeypatch.delenv("EDITCLONE_FFMPEG", raising=False)
    monkeypatch.delenv("EDITMETRY_FFMPEG", raising=False)
    assert paths.setting("FFMPEG", "default") == "default"
    monkeypatch.setenv("EDITMETRY_FFMPEG", "old")
    assert paths.setting("FFMPEG") == "old"
    monkeypatch.setenv("EDITCLONE_FFMPEG", "new")
    assert paths.setting("FFMPEG") == "new"


def test_safe_stem_turkish():
    assert paths.safe_stem("C:/x/Ham Kayıt İŞ (2).mp4") == "ham-kayit-is-2"
    assert paths.safe_stem("çğüşöı.mov") == "cgusoi"
    assert paths.safe_stem("???.mp4") == "file"


def test_cache_key_stable_and_sensitive(tmp_path):
    assert cache.key("a", {"y": 1, "x": 2}) == cache.key("a", {"x": 2, "y": 1})
    assert cache.key("a", 1) != cache.key("a", 2)
    f = tmp_path / "ham kayıt.bin"
    f.write_bytes(b"abc")
    assert cache.file_sha256(f) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_proc_error_carries_stderr_tail():
    with pytest.raises(proc.ProcError) as e:
        proc.run([proc.tool("ffprobe"), "-v", "error", "no-such-file.mp4"]) if shutil.which("ffprobe") else pytest.skip("ffprobe missing")
    assert e.value.returncode != 0 and "no-such-file" in e.value.tail


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_turkish_path_with_spaces_round_trip(tmp_path):
    d = paths.ensure_dir(tmp_path / "ham kayıt İŞ ğüşöç")
    video = d / "deneme çekim 1.mp4"
    proc.ffmpeg(["-f", "lavfi", "-i", "color=c=gray:s=108x192:r=30:d=0.5", "-pix_fmt", "yuv420p", video])
    info = proc.ffprobe_json(video)
    stream = info["streams"][0]
    assert (stream["width"], stream["height"]) == (108, 192)
    assert json.dumps(info)

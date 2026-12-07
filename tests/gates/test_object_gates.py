import json
import shutil
from pathlib import Path

import pytest

from editclone import schema
from editclone.cli import main
from tests.fixtures.make_object_gate_fixture import make_fixture


@pytest.mark.slow
@pytest.mark.parametrize("variant", ["correct", "pop", "reverse", "allowed", "priority", "separate",
                                     "fade", "abrupt-fade", "flash", "blink"])
def test_final_pixels_distinguish_the_siblings(tmp_path, variant):
    video = make_fixture(tmp_path, variant)
    log = video.parent / "apply-log.json"
    args = ["gates", str(video), "--apply-log", str(log), "--require-visual-checks",
            "--skip", "text,sync,loudness,black_frozen", "--allow-skipped"]
    truth = json.loads((tmp_path / "truth.json").read_text())
    assert main(args) == int(any(f is not None for f in truth.values()))
    report = json.loads(video.with_suffix(".gates.json").read_text(encoding="utf-8"))
    assert not schema.errors(report, "gates-report")
    for gate in report["gates"]:
        if gate["name"] in truth:
            expected = truth[gate["name"]]
            assert gate["status"] == ("passed" if expected is None else "failed")
            result, = gate["checks"]
            assert result.get("first_bad_f") == expected
            if expected is not None:
                assert Path(result["closeup"]).is_file()
    if variant == "correct":
        damaged = tmp_path / "damaged"
        shutil.copytree(video.parent, damaged)
        video, log = damaged / video.name, damaged / log.name
        args[1], args[3] = str(video), str(log)
        (damaged / "object-trace" / "1-0-11.png").unlink()
        assert main(args) == 1
        assert "z_order" in json.loads(video.with_suffix(".gates.json").read_text())["skipped"]
        with video.open("ab") as stream:
            stream.write(b"different render")
        assert main(args) == 1
        skipped = json.loads(video.with_suffix(".gates.json").read_text())["skipped"]
        assert {"pop_in", "z_order"}.issubset(skipped)
        log.write_text("{}")
        assert main(args) == 1

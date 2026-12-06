"""editclone doctor: one line per check, required MISSING -> exit 1, never a traceback."""
from __future__ import annotations

import json

from editclone import cli, doctor


def test_doctor_reports_every_check_and_exits_by_required_lines(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("EDITCLONE_LIBRARY", str(tmp_path / "no library"))
    monkeypatch.setenv("EDITCLONE_HYPERFRAMES", str(tmp_path / "missing hyperframes.mjs"))
    code = cli.main(["doctor", "--json"])
    report = json.loads(capsys.readouterr().out)
    names = [line["name"] for line in report["checks"]]
    for expected in ("python", "Pillow", "ffmpeg", "node", "hyperframes", "speech model", "ocr model", "library", "free disk"):
        assert any(n == expected or n.startswith(expected) for n in names), expected
    hf = next(line for line in report["checks"] if line["name"] == "hyperframes")
    assert hf["status"] == doctor.MISSING and "npm install" in hf["fix"]
    assert code == 1 and report["ok"] is False


def test_a_crashing_check_is_a_line_not_a_traceback(monkeypatch):
    def boom():
        raise RuntimeError("broken")
    monkeypatch.setattr(doctor, "check_disk", boom)
    lines = doctor.run()
    assert any(line["name"] == "disk" and "broken" in line["detail"] for line in lines)

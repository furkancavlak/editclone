"""Planner sound/look/footage fields and the footage check of `editclone brief --recording`."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from editclone import proc, schema
from editclone.library import profile
from editclone.paths import repo_root

FIXTURE = repo_root() / "tests" / "fixtures" / "profiles" / "library"
EDITOR = "mono-cut-editor"

EXTRA = {
    "sound": {"sfx_per_10s": 6.5, "sfx_on_join_share": 0.8, "music_bed": {"present": True, "lufs_below_voice": 18},
              "events": [{"on": "flash", "sfx": "whoosh"}]},
    "look": {"luma_mean": 150, "saturation_mean": 0.3, "notes": "bright"},
    "footage_requirements": {"framing": "head and shoulders", "headroom_min_h": 0.35, "camera_motion": "static tripod", "light": "even"},
}


def _video(path: Path, level: int, moving: bool) -> Path:
    h, w, n = 72, 128, 30
    frames = []
    for k in range(n):
        img = np.full((h, w, 3), level, np.uint8)
        if moving:
            img[:, (k * 8) % w: (k * 8) % w + 12] = 255 - level
        frames.append(img.tobytes())
    cmd = [proc.tool("ffmpeg"), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "10", "-i", "-",
           "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, input=b"".join(frames), check=True, capture_output=True)
    return path


@pytest.fixture()
def library(tmp_path):
    lib = tmp_path / "lib"
    shutil.copytree(FIXTURE, lib)
    path = lib / "editors" / EDITOR / "design.json"
    design = json.loads(path.read_text(encoding="utf-8"))
    design["planner"].update(EXTRA)
    design["planner"]["budget"] = {**design["planner"].get("budget", {}), "events_per_s": {"hook": [1, 2], "body": [0.3, 0.6]},
                                   "hook_events_first_3s": 4}
    path.write_text(json.dumps(design), encoding="utf-8")
    return lib


def test_new_design_fields_validate_and_old_files_stay_valid(library):
    for lib in (FIXTURE, library):
        design = json.loads((lib / "editors" / EDITOR / "design.json").read_text(encoding="utf-8"))
        assert schema.errors(design, "design") == []
    bad = json.loads((library / "editors" / EDITOR / "design.json").read_text(encoding="utf-8"))
    bad["planner"]["sound"]["sfx_on_join_share"] = 1.5
    assert schema.errors(bad, "design")


def test_brief_passes_the_fields_through_and_is_valid(library):
    doc = profile.planner_inputs(library, EDITOR)
    assert doc["profile"]["sound"]["sfx_per_10s"] == 6.5
    assert doc["profile"]["footage_requirements"]["headroom_min_h"] == 0.35
    assert doc["profile"]["budget"]["hook_events_first_3s"] == 4
    assert doc["footage_warnings"] == [] and doc["footage_measured"] is None
    assert "sound" not in doc["missing"]
    assert schema.errors(doc, "planner-inputs") == []
    old = profile.planner_inputs(FIXTURE, EDITOR)
    assert "sound" not in old["profile"] and schema.errors(old, "planner-inputs") == []


def test_dark_moving_recording_is_reported(library, tmp_path):
    rec = _video(tmp_path / "dark.mp4", 40, True)
    doc = profile.planner_inputs(library, EDITOR, rec)
    text = " | ".join(doc["footage_warnings"])
    assert "headroom >= 0.35 H" in text and "not measured" in text
    assert "background of this recording moves" in text
    assert "darker than the editor's look" in text
    assert doc["footage_measured"]["camera"] == "moving"
    assert schema.errors(doc, "planner-inputs") == []


def test_bright_static_recording_has_only_the_headroom_note(library, tmp_path):
    rec = _video(tmp_path / "ok.mp4", 150, False)
    doc = profile.planner_inputs(library, EDITOR, rec)
    assert doc["footage_measured"]["camera"] == "static"
    assert len(doc["footage_warnings"]) == 2  # headroom (unchecked) and the light note
    assert not any("darker" in w or "moves" in w for w in doc["footage_warnings"])

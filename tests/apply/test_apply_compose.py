from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from editclone import proc
from editclone.apply.compose import apply
from editclone.apply.compose import main as apply_main
from editclone.apply.sbs import side_by_side
from editclone.library.store import check_library

from apply_helpers import (RAW_H, RAW_W, decode_levels, make_library, make_recording, make_words, plan_doc,
                           read_frames, write_plan)

pytestmark = pytest.mark.slow

CX, CY = RAW_W // 2, RAW_H // 2


def _raw_index(frame: np.ndarray) -> int:
    left = float(frame[40:60, 20:40].mean())
    right = float(frame[40:60, RAW_W - 40:RAW_W - 20].mean())
    return decode_levels(left, right)


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    root = tmp_path_factory.mktemp("apply")
    recording = make_recording(root / "rec.mp4")
    words = make_words(root / "words.json")
    library = make_library(root)
    editor = library / "editors" / "test-editor"
    editor.mkdir(parents=True)
    (editor / "overrides.json").write_text(json.dumps({"schema": "editmetry.overrides/v1", "editor": "test-editor",
        "overrides": [{"effect": "box-overlay", "params": {"color": [255, 0, 0]}, "applies_to": ["box-late"]}]}), encoding="utf-8")
    placements = [
        {"id": "zoom", "effect": "zoom-two", "at_word": {"w": 2, "text": "three"}, "params": {"scale": 2.0}, "rule": "r01"},
        {"id": "box", "effect": "box-overlay", "at_f": 0, "until_f": 60, "params": {"size": 20}},
        {"id": "box-late", "effect": "box-overlay", "at_f": 60, "params": {"size": 20}},
    ]
    plan = write_plan(root / "plan.json", plan_doc(recording, words, library, placements, editor="test-editor"))
    final = apply(plan, root / "out")
    return {"root": root, "recording": recording, "final": final, "library": library,
            "frames": read_frames(final, RAW_W, RAW_H), "log": json.loads((root / "out" / "apply-log.json").read_text(encoding="utf-8"))}


def test_time_map_picks_the_recording_frames(rendered):
    frames = rendered["frames"]
    assert len(frames) == 84
    # 25 fps recording, kept [0, 1.6) + [2.0, 3.2) s on a 30 fps timeline, sample and hold
    for f, raw in ((0, 0), (10, 8), (47, 39), (48, 50), (55, 55)):
        assert _raw_index(frames[f]) == raw, f
    assert [item["raw_f"] for item in rendered["log"]["frames"][46:50]] == [38, 39, 50, 50]


def test_captions_style_overlay_is_drawn_before_the_transform(rendered):
    frames = rendered["frames"]
    before, after = frames[30].astype(int), frames[70].astype(int)
    # the 20 px box is drawn first; from frame 63 ("three") the 2x zoom enlarges the box together with the picture
    assert before[CY, CX].min() > 220
    assert before[CY, CX + 15].max() < 220
    assert after[CY, CX + 15, 0] > 200
    assert _raw_index(frames[70]) == 68


def test_owner_override_and_log(rendered):
    frames = rendered["frames"].astype(int)
    late = frames[61, CY, CX]
    assert late[0] > 200 and late[1] < 70 and late[2] < 70
    log = rendered["log"]
    assert log["schema"] == "editmetry.apply-log/v1"
    placements = {item["id"]: item for item in log["placements"]}
    assert (placements["zoom"]["start_f"], placements["zoom"]["end_f"], placements["zoom"]["stage"]) == (63, 84, "transform")
    assert placements["box-late"]["overrides"] == ["owner override"] and placements["box"]["overrides"] == []
    assert log["frames"][70]["layers"] == ["box-late", "zoom"]
    assert log["time_map"][1] == {"raw_start_s": 2.0, "raw_end_s": 3.2, "out_start_f": 48, "out_end_f": 84}


def test_sound_follows_the_time_map(rendered):
    info = proc.ffprobe_json(rendered["final"], entries="stream=codec_type,duration")
    audio = [s for s in info["streams"] if s["codec_type"] == "audio"]
    assert len(audio) == 1
    assert abs(float(audio[0]["duration"]) - 84 / 30) < 0.05


def test_synthetic_library_passes_the_check(rendered):
    problems = [line for line in check_library(rendered["library"]) if not line.startswith("editors/")]
    assert problems == []


def test_side_by_side_with_difference_panel(rendered):
    out = rendered["root"] / "sbs.mp4"
    side_by_side(rendered["recording"], rendered["final"], out, ("raw", "ours"), diff=True)
    info = proc.ffprobe_json(out, entries="stream=codec_type,width,height,nb_frames")
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert int(video["width"]) == RAW_W * 3
    assert int(video["height"]) > RAW_H


def test_cli_reports_a_bad_plan(tmp_path: Path, capsys):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"schema": "editmetry.apply-plan/v1"}), encoding="utf-8")
    args = type("Args", (), {"plan_json": str(plan), "out": str(tmp_path / "out"), "library": None, "draft": True})()
    assert apply_main(args) == 1
    assert "invalid apply plan" in capsys.readouterr().err
    args.plan_json = str(tmp_path / "missing.json")
    assert apply_main(args) == 2


@pytest.mark.slow
@pytest.mark.parametrize("use_drawtext", [True, False])
def test_side_by_side_labels_with_and_without_drawtext(tmp_path: Path, use_drawtext: bool):
    """FFmpeg builds without libfreetype have no drawtext: the labels are then drawn with Pillow, same layout."""
    from editclone.apply.sbs import ffmpeg_filters

    if use_drawtext and "drawtext" not in ffmpeg_filters():
        pytest.skip("this FFmpeg has no drawtext")
    folder = tmp_path / "yan yana İş ğü"
    folder.mkdir()
    a, b = folder / "a ç.mp4", folder / "b ş.mp4"
    proc.ffmpeg(["-f", "lavfi", "-i", "testsrc2=s=216x384:r=30:d=1", "-f", "lavfi", "-i", "sine=f=440:d=1",
                 "-shortest", "-pix_fmt", "yuv420p", a])
    proc.ffmpeg(["-f", "lavfi", "-i", "color=c=gray:s=216x384:r=30:d=1", "-f", "lavfi", "-i", "sine=f=220:d=1",
                 "-shortest", "-pix_fmt", "yuv420p", b])
    out = side_by_side(a, b, folder / "sbs.mp4", ("ref", "ours"), diff=True, use_drawtext=use_drawtext)
    info = proc.ffprobe_json(out, entries="stream=codec_type,width,height,nb_frames")
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (int(video["width"]), int(video["nb_frames"])) == (216 * 3, 30)
    assert any(s["codec_type"] == "audio" for s in info["streams"])

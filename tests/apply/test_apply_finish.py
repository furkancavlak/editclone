"""Sound effects track and grade of an apply plan (src/editclone/apply/finish.py)."""
from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from editclone import proc
from editclone.apply.compose import apply, build

from apply_helpers import RAW_H, RAW_W, make_library, make_recording, make_words, plan_doc, read_frames, write_plan

SR = 48000
FPS = 30


def write_click(path: Path, seconds: float = 0.1, amp: float = 0.8) -> Path:
    n = int(SR * seconds)
    t = np.arange(n) / SR
    data = (np.sin(2 * np.pi * 1000 * t) * amp * np.exp(-t * 20) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes(data.tobytes())
    return path


def decode_audio(path: Path) -> np.ndarray:
    raw = subprocess.run([proc.tool("ffmpeg"), "-v", "error", "-i", str(path), "-vn", "-f", "s16le", "-ac", "1", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, "<i2").astype(np.float32) / 32768


def onset_s(audio: np.ndarray, threshold: float) -> float:
    return float(np.argmax(np.abs(audio) > threshold)) / SR


def setup(tmp_path: Path, with_audio: bool = True, **extra):
    root = tmp_path
    recording = make_recording(root / "rec.mp4")
    if not with_audio:
        silent = root / "silent.mp4"
        subprocess.run([proc.tool("ffmpeg"), "-v", "error", "-y", "-i", str(recording), "-an", "-c:v", "copy", str(silent)], check=True)
        recording = silent
    words = make_words(root / "words.json")
    library = make_library(root)
    return recording, words, library


def box(id_="box", at=0, until=None):
    return {"id": id_, "effect": "box-overlay", "at_f": at, **({"until_f": until} if until else {}), "params": {"size": 20}}


def test_sfx_lands_on_its_frame_and_is_logged(tmp_path):
    recording, words, library = setup(tmp_path, with_audio=False)
    click = write_click(tmp_path / "click.wav")
    doc = plan_doc(recording, words, library, [box()],
                   sfx=[{"id": "hit", "path": str(click), "at_f": 30, "gain_db": 0},
                        {"path": str(click), "at_f": {"$word": 0, "offset_f": 2}, "gain_db": -12}], output=None)
    doc["output"] = {"width": RAW_W, "height": RAW_H, "fps": FPS, "loudness_lufs": None}
    doc["keep"] = [{"raw_start_s": 0.0, "raw_end_s": 1.6}]
    final = apply(write_plan(tmp_path / "plan.json", doc), tmp_path / "out")
    audio = decode_audio(final)
    assert abs(onset_s(audio, 0.03) - 17 / FPS) <= 1 / FPS
    assert abs(onset_s(audio[SR * 8 // 10:], 0.03) + 0.8 - 30 / FPS) <= 1 / FPS
    log = json.loads((tmp_path / "out" / "apply-log.json").read_text(encoding="utf-8"))
    assert [(e["id"], e["at_f"], e["gain_db"]) for e in log["sfx"]][1] == ("hit", 30, 0.0)
    assert [e["at_f"] for e in log["sfx"]] == [17, 30]


def test_sfx_on_a_silent_recording_and_peak_limit(tmp_path):
    recording, words, library = setup(tmp_path, with_audio=False)
    click = write_click(tmp_path / "click.wav", amp=1.0)
    doc = plan_doc(recording, words, library, [box()], sfx=[{"path": str(click), "at_f": 15, "gain_db": 6}])
    doc["keep"] = [{"raw_start_s": 0.0, "raw_end_s": 1.6}]
    final = apply(write_plan(tmp_path / "plan.json", doc), tmp_path / "out")
    audio = decode_audio(final)
    assert abs(onset_s(audio, 0.05) - 15 / FPS) <= 1 / FPS
    assert np.abs(audio).max() <= 0.95  # limiter keeps it near -1 dBFS (AAC adds a little)


def test_effect_record_sound_and_opt_out(tmp_path):
    recording, words, library = setup(tmp_path, with_audio=False)
    click = write_click(library / "effects" / "box-overlay" / "hit.wav")
    ej = library / "effects" / "box-overlay" / "effect.json"
    doc = json.loads(ej.read_text(encoding="utf-8"))
    doc["sound"] = [{"file": "hit.wav", "at_rel_f": 3, "gain_db": 0}]
    ej.write_text(json.dumps(doc), encoding="utf-8")
    plan = plan_doc(recording, words, library, [box("a", 20), {**box("b", 50), "sound": False}])
    plan["keep"] = [{"raw_start_s": 0.0, "raw_end_s": 2.0}]
    p = write_plan(tmp_path / "plan.json", plan)
    built = build(p, tmp_path / "out")[0]
    assert [(e["id"], e["at_f"]) for e in built["_sfx"]] == [("a-sound0", 23)]
    final = apply(p, tmp_path / "out")
    audio = decode_audio(final)
    assert abs(onset_s(audio, 0.05) - 23 / FPS) <= 1 / FPS
    assert np.abs(audio[int(2.0 * SR) // 2 + SR // 2:]).max() < 0.05  # nothing at frame 53 (placement b opted out)


@pytest.mark.parametrize("bad, text", [({"path": "missing.wav", "at_f": 3}, "does not exist"),
                                      ({"path": "x", "at_f": 5000}, "outside the output"),
                                      ({"path": "x", "at_f": {"$word": 99}}, "word 99")])
def test_bad_sfx_is_rejected(tmp_path, bad, text):
    recording, words, library = setup(tmp_path)
    click = write_click(tmp_path / "click.wav")
    if bad["path"] == "x":
        bad = {**bad, "path": str(click)}
    p = write_plan(tmp_path / "plan.json", plan_doc(recording, words, library, [box()], sfx=[bad]))
    with pytest.raises(ValueError, match=text):
        build(p, tmp_path / "out")


def test_bad_sfx_schema(tmp_path):
    recording, words, library = setup(tmp_path)
    p = write_plan(tmp_path / "plan.json", plan_doc(recording, words, library, [box()], sfx=[{"path": "a.wav"}]))
    with pytest.raises(ValueError, match="invalid apply plan"):
        build(p, tmp_path / "out")


def test_grade_changes_only_its_range_and_never_the_overlay(tmp_path):
    recording, words, library = setup(tmp_path)
    plan = plan_doc(recording, words, library, [box("white", 0, 60)])
    plan["keep"] = [{"raw_start_s": 0.0, "raw_end_s": 2.0}]
    base = read_frames(apply(write_plan(tmp_path / "p0.json", plan), tmp_path / "o0"), RAW_W, RAW_H).astype(int)
    plan["grade"] = [{"from_f": 20, "to_f": 40, "exposure": 1.0, "contrast": 1.0, "saturation": 1.0, "temperature": 0}]
    graded = read_frames(apply(write_plan(tmp_path / "p1.json", plan), tmp_path / "o1"), RAW_W, RAW_H).astype(int)
    corner = (slice(5, 15), slice(5, 15))
    for f in (5, 45):
        assert np.abs(graded[f] - base[f]).mean() < 0.5, f  # lossy encode: compare the mean
    assert graded[30][corner].mean() > base[30][corner].mean() + 10
    cx, cy = RAW_W // 2, RAW_H // 2
    assert np.abs(graded[30][cy - 4:cy + 4, cx - 4:cx + 4] - base[30][cy - 4:cy + 4, cx - 4:cx + 4]).mean() < 3  # white box ungraded
    log = json.loads((tmp_path / "o1" / "apply-log.json").read_text(encoding="utf-8"))
    assert log["grade"][0]["from_f"] == 20 and log["grade"][0]["exposure"] == 1.0


def test_no_grade_no_sfx_is_unchanged(tmp_path):
    recording, words, library = setup(tmp_path)
    plan = plan_doc(recording, words, library, [box()])
    plan["keep"] = [{"raw_start_s": 0.0, "raw_end_s": 1.0}]
    a = apply(write_plan(tmp_path / "a.json", plan), tmp_path / "a")
    b = apply(write_plan(tmp_path / "b.json", {**plan, "sfx": [], "grade": []}), tmp_path / "b")
    assert np.array_equal(read_frames(a, RAW_W, RAW_H), read_frames(b, RAW_W, RAW_H))
    assert np.array_equal(decode_audio(a), decode_audio(b))
    log = json.loads((tmp_path / "a" / "apply-log.json").read_text(encoding="utf-8"))
    assert log["sfx"] == [] and log["grade"] == []


def test_grade_frame_math():
    from editclone.apply.finish import check_grade, grade_frame
    img = np.full((4, 4, 3), 100, np.uint8)
    g = check_grade([{"exposure": 1.0}], 10)[0]
    assert grade_frame(img, g)[0, 0].tolist() == [200, 200, 200]
    warm = grade_frame(img, check_grade([{"temperature": 1.0}], 10)[0])[0, 0]
    assert warm[0] > warm[1] > warm[2]
    assert grade_frame(img, check_grade([{"saturation": 0}], 10)[0])[0, 0].tolist() == [100, 100, 100]
    with pytest.raises(ValueError, match="grade\\[0\\]"):
        check_grade([{"from_f": 8, "to_f": 20}], 10)

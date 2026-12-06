"""Finished-video gates on synthetic media: a few seconds of ffmpeg-made video, a tone. No OCR model (a fake reader stands
in for EasyOCR where the logic is tested)."""
from __future__ import annotations

import argparse
import json
import pathlib

import cv2
import numpy as np
import pytest
import soundfile as sf

from editmetry import proc
from editmetry.check.compare import compare
from editmetry.gates import black_frozen as KB
from editmetry.gates import common as O
from editmetry.gates import loudness as KL
from editmetry.gates import run as KR
from editmetry.gates import sync as KS
from editmetry.gates import text as KT

FPS_ = 10


def moving(i, w, h):
    f = np.zeros((h, w, 3), np.uint8)
    x = (i * 9) % w
    f[:, :, 1] = np.linspace(40, 200, w, dtype=np.uint8)[None, :]
    f[h // 4:h * 2 // 3, x:x + w // 5] = (255, 80, 40)
    return f


def card(w, h):
    f = np.full((h, w, 3), (20, 40, 30), np.uint8)
    cv2.putText(f, "CARD", (w // 8, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 2.0 * w / 320, (255, 255, 255), 6, cv2.LINE_AA)
    return f


def make_video(path, parts, size=(320, 180), audio_s=None, audio_db=-20.0):
    """parts = [(kind, seconds)] kind: moving | black | card | frozen | empty. Audio: 1 kHz tone at audio_db dBFS (RMS)."""
    w, h = size
    frames = []
    for kind, sec in parts:
        for i in range(int(sec * FPS_)):
            frames.append({"moving": lambda: moving(i, w, h), "black": lambda: np.zeros((h, w, 3), np.uint8), "card": lambda: card(w, h),
                           "frozen": lambda: moving(7, w, h), "empty": lambda: np.full((h, w, 3), 128, np.uint8)}[kind]())
    total = len(frames) / FPS_
    sec = audio_s if audio_s is not None else total
    t = np.arange(int(48000 * sec)) / 48000
    a = (np.sin(2 * np.pi * 1000 * t) * 10 ** (audio_db / 20) * np.sqrt(2)).astype(np.float32)
    wav = pathlib.Path(str(path) + ".wav")
    sf.write(str(wav), a, 48000)
    O.ffmpeg_bytes(["-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS_), "-i", "-", "-i", wav,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14", "-c:a", "aac", "-b:a", "192k", path],
                   stdin=np.stack(frames).tobytes())
    return path


def test_analysis_size_keeps_the_aspect_ratio() -> None:
    assert O.analysis_size(1920, 1080) == (192, 108)
    assert O.analysis_size(1080, 1920) == (108, 192)        # vertical reels are not squeezed into 192x108


@pytest.mark.slow
def test_black_and_frozen_are_caught(tmp_path) -> None:
    v = make_video(tmp_path / "a.mp4", [("moving", 2), ("black", 1), ("moving", 1), ("frozen", 7), ("moving", 1)])
    r = KB.check(str(v))
    assert r["status"] == O.FAILED
    assert len(r["black"]) == 1 and abs(r["black"][0][0] - 2.0) < 0.2 and abs(r["black"][0][1] - 3.0) < 0.2
    assert len(r["frozen"]) == 1 and r["frozen"][0][1] - r["frozen"][0][0] >= 6.0 and abs(r["frozen"][0][0] - 4.0) < 0.3


@pytest.mark.slow
def test_held_card_is_not_a_false_alarm_also_vertical(tmp_path) -> None:
    for size in ((320, 180), (180, 320)):
        v = make_video(tmp_path / ("b%d.mp4" % size[0]), [("moving", 2), ("card", 3.5), ("moving", 2), ("black", 0.3), ("moving", 1)], size)
        r = KB.check(str(v))
        assert r["status"] == O.PASSED, r["reasons"]
        assert r["numbers"]["held_cards"] == 1 and r["numbers"]["longest_still_s"] >= 3.0
    assert r["numbers"]["analysis_size"] == [108, 192]


@pytest.mark.slow
def test_empty_frame_is_caught(tmp_path) -> None:
    v = make_video(tmp_path / "c.mp4", [("moving", 1), ("empty", 2), ("moving", 1)])
    r = KB.check(str(v))
    assert r["status"] == O.FAILED and len(r["empty"]) == 1


@pytest.mark.slow
def test_loudness_against_target(tmp_path) -> None:
    v = make_video(tmp_path / "d.mp4", [("moving", 4)], audio_db=-23.0)
    r = KL.check(str(v))                                    # default -14: must fail
    assert r["status"] == O.FAILED and r["numbers"]["lufs"] < -20
    assert KL.check(str(v), target=-23.0, tolerance=1.0)["status"] == O.PASSED
    r3 = KL.check(str(v), target=-23.0, tolerance=1.0, peak_max=-30.0)
    assert r3["status"] == O.FAILED and any("true peak" in n for n in r3["reasons"])


@pytest.mark.slow
def test_silent_video_fails_loudness(tmp_path) -> None:
    v = make_video(tmp_path / "e.mp4", [("moving", 2)])
    silent = tmp_path / "silent.mp4"
    proc.ffmpeg(["-i", v, "-an", "-c:v", "copy", silent])
    assert KL.check(str(silent))["status"] == O.FAILED


@pytest.mark.slow
def test_sync_stream_lengths_and_expected_length(tmp_path) -> None:
    v = make_video(tmp_path / "f.mp4", [("moving", 4)], audio_s=5.0)
    r = KS.check(str(v))
    assert r["status"] == O.FAILED and any("audio stream" in n for n in r["reasons"])
    ok = make_video(tmp_path / "ok.mp4", [("moving", 4)])
    assert KS.check(str(ok), expected_s=4.0)["status"] == O.PASSED
    r2 = KS.check(str(ok), expected_s=3.4)
    assert r2["status"] == O.FAILED and any("expected 3.400 s" in n for n in r2["reasons"])


class FakeOCR:
    """stands in for EasyOCR: full frame -> the given boxes; a frame shrunk to phone width -> only boxes still >= 9 px high"""

    def __init__(self, boxes):
        self.boxes = boxes      # [(x0, y0, x1, y1, text)] at full size

    def readtext(self, img):
        h, w = img.shape[:2]
        f = self.full_w / w
        out = []
        for x0, y0, x1, y1, t in self.boxes:
            if (y1 - y0) / f >= 9:
                out.append(([[x0 / f, y0 / f], [x1 / f, y0 / f], [x1 / f, y1 / f], [x0 / f, y1 / f]], t, 0.95))
        return out


def test_text_gate_scales_by_the_shorter_side_and_phone_width() -> None:
    img = np.zeros((1920, 1080, 3), np.uint8)         # vertical reel
    ocr = FakeOCR([(100, 200, 900, 300, "big heading"),           # 100 px: readable at 360 wide (33 px)
                   (100, 900, 600, 960, "caption line"),          # 60 px: >= 48 (shorter side 1080) but 20 px on the phone: readable
                   (100, 1300, 500, 1320, "tiny grey description"),  # 20 px: 6.7 px on the phone, below 48: information only
                   (100, 1500, 900, 1550, "medium text not readable")])   # 50 px >= 48, missing from the phone pass below
    ocr.full_w = 1080
    real = ocr.readtext

    def readtext(im):
        res = real(im)
        return [r for r in res if im.shape[1] == 1080 or r[1] != "medium text not readable"]
    ocr.readtext = readtext
    readable, unreadable, small = KT.inspect_frame(img, ocr, lang="en")
    assert [i["text"] for i in readable] == ["big heading", "caption line"]
    assert [i["text"] for i in small] == ["tiny grey description"]
    assert [i["text"] for i in unreadable] == ["medium text not readable"]
    assert unreadable[0]["phone_height_px"] == pytest.approx(50 / 3, abs=0.1)     # 1080 -> 360 wide = factor 3


def test_text_gate_without_ocr_is_skipped(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(KT, "model_ready", lambda: (False, "easyocr not installed"))
    r = KT.check(str(tmp_path / "x.mp4"))
    assert r["status"] == O.SKIPPED and "SKIPPED" in r["summary"]


def _args(video, report, **kw):
    base = dict(video=str(video), lufs=-14.0, tolerance=1.0, expected_seconds=None, ocr_frames=8, min_height=48, lang="auto",
                report=str(report), skip="", allow_skipped=False)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.mark.slow
def test_gates_command_report_and_result(tmp_path, capsys) -> None:
    v = make_video(tmp_path / "k.mp4", [("moving", 3)], audio_db=-14.5)
    rep = tmp_path / "r.json"
    assert KR.main(_args(v, rep, lufs=-14.5, skip="text")) == 1            # a skipped gate is not a pass
    out = capsys.readouterr().out.strip().splitlines()
    assert out[-1] == "RESULT: INCOMPLETE" and any(line.startswith("SKIPPED: text") for line in out)
    j = json.loads(rep.read_text(encoding="utf-8"))
    assert j["result"] == "INCOMPLETE" and [g["name"] for g in j["gates"]] == KR.GATES and j["skipped"] == ["text"]
    assert KR.main(_args(v, rep, lufs=-14.5, skip="text", allow_skipped=True)) == 0
    assert capsys.readouterr().out.strip().splitlines()[-1] == "RESULT: INCOMPLETE"
    assert KR.main(_args(v, rep, lufs=-30.0, skip="text", allow_skipped=True)) == 1   # a failing gate always exits 1
    assert capsys.readouterr().out.strip().splitlines()[-1] == "RESULT: FAILED"


def test_check_compare_does_not_count_unmeasured_as_a_match() -> None:
    m = {"source": {"duration_s": 10.0, "fps": 30.0}, "shots": [], "motion": [], "caption_groups": []}
    items = {i["id"]: i for i in compare(m, m, {})}
    assert items["caption_coverage"]["in_range"] is False        # no speech measured on either side
    assert items["speech_gap_p90"]["in_range"] is False
    assert items["shot_len_median"]["in_range"] is False
    assert items["zoom_scale_median"]["in_range"] is True         # no zooms on either side, counted by zooms_per_10s
    assert sum(i["in_range"] for i in items.values()) < 8

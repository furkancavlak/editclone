from __future__ import annotations

import shutil
import sys
import time
import types
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from editclone import proc, schema
from editclone.render import compose
from editclone.render.compose import _video_info, composite
from editclone.render.overlay import render_overlay
from tests.fixtures.make_fixture import build
from tests.render_overlay.helpers import timeline_12


def _read_png(piece: dict, absolute_frame: int) -> np.ndarray:
    local = absolute_frame - int(piece["start_f"]) + 1
    image = _read_image(Path(piece["dir"]) / f"frame_{local:06d}.png")
    assert image is not None
    return image


def _read_image(path: Path) -> np.ndarray:
    """OpenCV's Windows filename API is not Unicode-safe; decode bytes instead."""
    return cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_UNCHANGED)


def _video_frame(path: Path, frame: int) -> np.ndarray:
    capture = cv2.VideoCapture(str(path))
    try:
        capture.set(cv2.CAP_PROP_POS_FRAMES, frame)
        ok, image = capture.read()
    finally:
        capture.release()
    assert ok
    return image


def _base_video(tmp_path: Path) -> Path:
    fixture_dir = tmp_path / "fixture"
    build(fixture_dir, "base", (540, 960))
    base = tmp_path / "base-10s.mp4"
    proc.ffmpeg(
        [
            "-loglevel",
            "error",
            "-i",
            fixture_dir / "base.mp4",
            "-t",
            "10",
            "-vf",
            "scale=1080:1920",
            "-r",
            "30",
            "-frames:v",
            "300",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            base,
        ],
        timeout=300,
    )
    return base


@pytest.mark.slow
def test_real_hyperframes_timing_active_safe_cache_and_composite(
    tmp_path: Path, monkeypatch
) -> None:
    timeline, words = timeline_12()
    monkeypatch.setenv("EDITCLONE_CACHE", str(tmp_path / "ön bellek"))
    output = tmp_path / "çıktı Türkçe boşluk"

    started = time.perf_counter()
    pieces = render_overlay(timeline, words, output)
    cold_s = time.perf_counter() - started
    started = time.perf_counter()
    warm = render_overlay(timeline, words, output)
    warm_s = time.perf_counter() - started
    assert [(item["start_f"], item["end_f"]) for item in pieces] == [(0, 128), (180, 300)]
    assert [item["cached"] for item in pieces] == [False, False]
    assert [item["cached"] for item in warm] == [True, True]
    assert warm_s < cold_s

    for piece in pieces:
        assert len(list(Path(piece["dir"]).glob("frame_*.png"))) == piece["end_f"] - piece["start_f"]
        for png in Path(piece["dir"]).glob("frame_*.png"):
            image = _read_image(png)
            assert image.shape == (1920, 1080, 4)
            alpha = image[:, :, 3]
            outside = alpha.copy()
            outside[192:1537, 65:1016] = 0
            assert not np.any(outside)

    active_counts = []
    for group in timeline["captions"]:
        piece = next(item for item in pieces if item["start_f"] <= group["out_start_f"] < item["end_f"])
        start = _read_png(piece, group["out_start_f"])
        last = _read_png(piece, group["out_end_f"] - 1)
        assert np.count_nonzero(start[:, :, 3]) > 1000
        assert np.count_nonzero(last[:, :, 3]) > 1000
        if group["out_start_f"] > piece["start_f"]:
            before = _read_png(piece, group["out_start_f"] - 1)
            assert not np.any(before[:, :, 3])
        if group["out_end_f"] < piece["end_f"]:
            after = _read_png(piece, group["out_end_f"])
            assert not np.any(after[:, :, 3])
        for word in group["words"]:
            middle = (word["out_start_f"] + word["out_end_f"]) // 2
            image = _read_png(piece, middle)
            b, g, r = (image[:, :, channel].astype(np.int16) for channel in range(3))
            active = (
                (np.abs(b - 74) < 8)
                & (np.abs(g - 225) < 8)
                & (np.abs(r - 255) < 8)
                & (image[:, :, 3] > 200)
            )
            active_counts.append(int(np.count_nonzero(active)))
    assert min(active_counts) > 100
    turkish = _read_png(pieces[0], timeline["captions"][3]["out_start_f"] + 5)
    assert np.count_nonzero(turkish[:, :, 3]) > 10_000

    base = _base_video(tmp_path)
    final = composite(base, pieces, base, output / "final.mp4")
    assert _video_info(final)["frames"] == 300
    gap_diff = np.mean(
        np.abs(_video_frame(final, 150).astype(np.int16) - _video_frame(base, 150).astype(np.int16))
    )
    ink_diff = np.mean(
        np.abs(_video_frame(final, 66).astype(np.int16) - _video_frame(base, 66).astype(np.int16))
    )
    assert ink_diff > gap_diff + 1.0
    decoded_final = tmp_path / "final-ascii.mp4"
    shutil.copyfile(final, decoded_final)

    def yellow_pixels(path: Path, frame: int) -> int:
        image = _video_frame(path, frame)
        b, g, r = (image[:, :, channel].astype(np.int16) for channel in range(3))
        return int(
            np.count_nonzero(
                (np.abs(b - 74) < 35) & (np.abs(g - 225) < 35) & (np.abs(r - 255) < 35)
            )
        )

    def yellow_excess(frame: int) -> int:
        return yellow_pixels(decoded_final, frame) - yellow_pixels(base, frame)

    for group in timeline["captions"]:
        assert yellow_excess(group["out_start_f"]) > 500
        assert yellow_excess(group["out_end_f"] - 1) > 500
        if group["out_start_f"] > 0:
            assert yellow_excess(group["out_start_f"] - 1) < 100
        if group["out_end_f"] < 300:
            assert yellow_excess(group["out_end_f"]) < 100
    assert yellow_excess(150) < 100

    sample = Path(pieces[0]["dir"]) / "frame_000001.png"
    many_pieces = []
    for index in range(40):
        directory = tmp_path / "kırk aralık" / f"range-{index:02d}"
        directory.mkdir(parents=True)
        shutil.copyfile(sample, directory / "frame_000001.png")
        many_pieces.append(
            {
                "start_f": index * 2,
                "end_f": index * 2 + 1,
                "dir": str(directory),
                "pattern": "frame_%06d.png",
                "cached": False,
            }
        )
    forty = composite(base, many_pieces, base, output / "forty-ranges.mp4", draft=True)
    assert _video_info(forty)["frames"] == 300
    probe = proc.ffprobe_json(forty, entries="stream=codec_type,duration:format=duration")
    audio_stream = next(item for item in probe["streams"] if item["codec_type"] == "audio")
    assert abs(float(audio_stream["duration"]) - 10.0) < 0.05

    plan = {
        "schema": "editmetry.edit-plan/v1",
        "source": {
            "raw_path": str(base),
            "raw_sha256": "0" * 64,
            "words_file": "words.json",
            "style_card": "fast-challenge-v1",
            "planner": "auto",
        },
        "output": {"width": 1080, "height": 1920, "fps": 30},
        "segments": [
            {
                "id": "s1",
                "from": {"w": 0, "edge": "start", "text": words[0]["text"]},
                "to": {"w": len(words) - 1, "edge": "end", "text": words[-1]["text"]},
                "reason": "fixture span",
                "suggestion": False,
            }
        ],
        "events": [],
    }
    words_document = {
        "schema": "editmetry.words/v1",
        "source_sha256": "0" * 64,
        "language": "tr",
        "model": "fixture",
        "words": words,
    }
    assert schema.errors(plan, "edit-plan") == []
    assert schema.errors(words_document, "words") == []
    plan_path = tmp_path / "edit-plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "words.json").write_text(
        json.dumps(words_document, ensure_ascii=False), encoding="utf-8"
    )
    compile_module = types.ModuleType("editclone.plan.compile")
    compile_module.compile = lambda *_args, **_kwargs: timeline
    base_module = types.ModuleType("editclone.render.base")
    base_module.render_base = lambda *_args, **_kwargs: base
    audio_module = types.ModuleType("editclone.render.audio")
    audio_module.render_audio = lambda *_args, **_kwargs: base
    monkeypatch.setitem(sys.modules, "editclone.plan.compile", compile_module)
    monkeypatch.setitem(sys.modules, "editclone.render.base", base_module)
    monkeypatch.setitem(sys.modules, "editclone.render.audio", audio_module)
    end_to_end = output / "end to end"
    rendered = compose.render(plan_path, end_to_end)
    assert rendered.is_file()
    assert (end_to_end / "captions.srt").read_text(encoding="utf-8").count(" --> ") == 12
    render_log = json.loads((end_to_end / "render-log.json").read_text(encoding="utf-8"))
    assert render_log["schema"] == "editmetry.render-log/v1"
    assert render_log["cache"] == {"overlay_ranges": 2, "hits": 2}

    (output / "acceptance-metrics.txt").write_text(
        "\n".join(
            (
                f"cold_s={cold_s:.3f}",
                f"warm_s={warm_s:.3f}",
                f"hyperframes_fps={248 / cold_s:.3f}",
                f"gap_mean_abs_diff={gap_diff:.3f}",
                f"ink_mean_abs_diff={ink_diff:.3f}",
            )
        )
        + "\n",
        encoding="utf-8",
    )

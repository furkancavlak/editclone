from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from editclone import proc
from editclone.render import base
from editclone.render.audio import _loudnorm_stats, render_audio
from editclone.render.base import mux, render_base

from render_base_helpers import (
    all_luma,
    estimated_scale,
    expected_crop,
    extract_frame,
    load_json,
    mad,
    probe,
    timeline_for,
)


_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures"
if os.fspath(_FIXTURE_DIR) not in sys.path:
    sys.path.insert(0, os.fspath(_FIXTURE_DIR))
from make_fixture import build  # noqa: E402


@pytest.fixture(scope="module")
def rendered(tmp_path_factory: pytest.TempPathFactory) -> dict:
    root = tmp_path_factory.mktemp("render-base") / "ham görüntü ç ğ ı ö ş ü"
    truth_path = build(root, "base", (1080, 1920))
    raw = truth_path.with_name("base.mp4")
    timeline = timeline_for(raw, width=1080, height=1920, fps=30.0)
    output = root / "çıktı alanı"
    video = render_base(timeline, raw, output)
    audio = render_audio(timeline, raw, output)
    final = mux(video, audio, output / "final sonuç.mp4")
    return {
        "root": root,
        "raw": raw,
        "truth": load_json(truth_path),
        "timeline": timeline,
        "output": output,
        "video": video,
        "audio": audio,
        "final": final,
    }


@pytest.mark.slow
def test_video_contract_and_exact_cuts(rendered: dict):
    info = probe(rendered["video"])
    stream = next(item for item in info["streams"] if item["codec_type"] == "video")
    assert stream["codec_name"] == "h264"
    assert stream["pix_fmt"] == "yuv420p"
    assert (stream["width"], stream["height"]) == (1080, 1920)
    assert stream["r_frame_rate"] == "30/1"
    assert int(stream["nb_frames"]) == rendered["timeline"]["output"]["frames"] == 240

    pairs = ((0, 15), (74, 89), (75, 120), (164, 209), (165, 300), (239, 374))
    differences = []
    for output_frame, raw_frame in pairs:
        actual = extract_frame(rendered["video"], output_frame, rendered["output"], "actual")
        expected_raw = extract_frame(rendered["raw"], raw_frame, rendered["output"], "raw")
        differences.append(mad(actual, expected_crop(expected_raw)))
    assert max(differences) < 5.0
    luma = all_luma(rendered["video"])
    assert len(luma) == 240
    assert float(np.min(np.mean(luma, axis=(1, 2)))) > 8.0


@pytest.mark.slow
def test_transform_scales(rendered: dict):
    def scale(output_frame: int, raw_frame: int) -> float:
        source = expected_crop(extract_frame(rendered["raw"], raw_frame, rendered["output"], "scale-raw"))
        actual = extract_frame(rendered["video"], output_frame, rendered["output"], "scale-out")
        return estimated_scale(source, actual)

    assert scale(14, 29) == pytest.approx(1.0, abs=0.005)
    assert scale(30, 45) == pytest.approx(1.12, abs=0.01)
    assert scale(234, 369) == pytest.approx(1.06, abs=0.01)


@pytest.mark.slow
def test_audio_levels_boundaries_and_sync(rendered: dict, tmp_path: Path):
    samples, rate = sf.read(rendered["audio"], dtype="float32", always_2d=True)
    assert rate == 48_000
    assert len(samples) == 240 * 1600
    assert len(samples) / rate == pytest.approx(240 / 30, abs=0.001)
    for boundary_f in (75, 165):
        boundary_sample = boundary_f * 1600
        jump = float(np.max(np.abs(samples[boundary_sample] - samples[boundary_sample - 1])))
        assert jump < 0.05

    measurement = proc.ffmpeg(
        [
            "-loglevel",
            "info",
            "-i",
            rendered["audio"],
            "-af",
            "loudnorm=I=-14:TP=-1:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    stats = _loudnorm_stats(measurement.stderr)
    assert float(stats["input_i"]) == pytest.approx(-14.0, abs=0.5)
    assert float(stats["input_tp"]) <= -1.0

    expected_hit = (75 + round((4.6 - 4.0) * 30)) * 1600
    window = 240
    offsets = np.arange(-1600, 1601, 80)
    energies = [float(np.mean(samples[expected_hit + offset : expected_hit + offset + window] ** 2)) for offset in offsets]
    measured_offset = int(offsets[int(np.argmax(energies))])
    assert abs(measured_offset) <= 1600

    final_info = probe(rendered["final"])
    codecs = {item["codec_type"]: item["codec_name"] for item in final_info["streams"]}
    assert codecs == {"video": "h264", "audio": "aac"}


@pytest.mark.slow
def test_cache_hit_and_changed_segment_rerenders(rendered: dict, monkeypatch: pytest.MonkeyPatch):
    calls = 0
    real_ffmpeg = base.proc.ffmpeg

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_ffmpeg(*args, **kwargs)

    monkeypatch.setattr(base.proc, "ffmpeg", counted)
    assert render_base(rendered["timeline"], rendered["raw"], rendered["output"]) == rendered["video"]
    assert calls == 0
    assert load_json(rendered["output"] / "render-base-log.json")["cache_hit"] is True

    changed = json.loads(json.dumps(rendered["timeline"]))
    changed["segments"][0]["raw_start_s"] += 1 / 30
    changed["segments"][0]["raw_end_s"] += 1 / 30
    render_base(changed, rendered["raw"], rendered["output"])
    assert calls >= 1
    assert load_json(rendered["output"] / "render-base-log.json")["cache_hit"] is False


def _convert(raw: Path, destination: Path, video_filter: str, fps: int, audio: bool = True) -> None:
    command: list[str | os.PathLike] = [
        "-loglevel",
        "error",
        "-i",
        raw,
        "-vf",
        video_filter,
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
    ]
    command.extend(["-c:a", "copy"] if audio else ["-an"])
    command.append(destination)
    proc.ffmpeg(command)


@pytest.mark.slow
def test_raw_fps_aspect_and_no_audio(tmp_path: Path):
    truth_path = build(tmp_path / "source", "base", (540, 960))
    source = truth_path.with_name("base.mp4")
    variants = [
        ("landscape-60.mp4", "scale=304:540:flags=lanczos,pad=960:540:(ow-iw)/2:0:black,fps=60", 60, 960, 540),
        ("vertical-25.mp4", "fps=25", 25, 540, 960),
    ]
    for name, video_filter, fps, width, height in variants:
        raw = tmp_path / name
        _convert(source, raw, video_filter, fps)
        timeline = timeline_for(raw, width=width, height=height, fps=float(fps))
        out_dir = tmp_path / f"out-{fps}"
        video = render_base(timeline, raw, out_dir, draft=True)
        stream = next(item for item in probe(video)["streams"] if item["codec_type"] == "video")
        assert int(stream["nb_frames"]) == 240
        for output_frame, start_s in ((0, 0.5), (75, 4.0), (165, 10.0)):
            actual = extract_frame(video, output_frame, out_dir, f"actual-{fps}")
            raw_frame = extract_frame(raw, round(start_s * fps), out_dir, f"raw-{fps}")
            assert mad(actual, expected_crop(raw_frame)) < 6.0

    silent_raw = tmp_path / "sessiz çekim.mp4"
    _convert(source, silent_raw, "fps=30", 30, audio=False)
    silent_timeline = timeline_for(silent_raw, width=540, height=960, fps=30.0, has_audio=False)
    silent_audio = render_audio(silent_timeline, silent_raw, tmp_path / "sessiz çıktı")
    silence, rate = sf.read(silent_audio, dtype="float32", always_2d=True)
    assert rate == 48_000 and len(silence) == 240 * 1600
    assert not np.any(silence)
    assert "rendered silence" in " ".join(load_json(silent_audio.parent / "render-base-log.json")["warnings"])


def test_bad_timeline_and_mux_mismatch_fail(tmp_path: Path, rendered: dict):
    bad = json.loads(json.dumps(rendered["timeline"]))
    bad["segments"][1]["out_start_f"] += 1
    with pytest.raises(ValueError, match="tile"):
        render_base(bad, rendered["raw"], tmp_path)

    short_audio = tmp_path / "short.wav"
    proc.ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo:d=1",
            "-c:a",
            "pcm_s16le",
            short_audio,
        ]
    )
    with pytest.raises(ValueError, match="more than one frame"):
        mux(rendered["video"], short_audio, tmp_path / "bad.mp4")

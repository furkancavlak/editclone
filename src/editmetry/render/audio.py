"""Sample-accurate timeline audio rendering and loudness normalization."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from editmetry import proc
from editmetry.render.base import _read_log, _validate_timeline, _write_log


_SAMPLE_RATE = 48_000
_SAMPLES_PER_FRAME = _SAMPLE_RATE // 30
_FADE_SAMPLES = int(0.015 * _SAMPLE_RATE)


def _loudnorm_stats(stderr: str) -> dict[str, Any]:
    matches = re.findall(r"\{\s*\"input_i\".*?\}", stderr, flags=re.DOTALL)
    if not matches:
        raise ValueError("ffmpeg loudnorm did not report measurements")
    try:
        value = json.loads(matches[-1])
    except json.JSONDecodeError as exc:
        raise ValueError("ffmpeg loudnorm reported invalid JSON") from exc
    required = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if any(key not in value for key in required):
        raise ValueError("ffmpeg loudnorm report is incomplete")
    return value


def _finite_stat(stats: dict[str, Any], key: str) -> float:
    try:
        value = float(stats[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"ffmpeg loudnorm returned an invalid {key}") from exc
    if not math.isfinite(value):
        raise ValueError(f"ffmpeg loudnorm returned a non-finite {key}")
    return value


def _audio_filter(timeline: dict) -> str:
    segments = timeline["segments"]
    chains: list[str] = []
    if len(segments) == 1:
        inputs = ["0:a:0"]
    else:
        labels = "".join(f"[source{i}]" for i in range(len(segments)))
        chains.append(f"[0:a:0]asplit={len(segments)}{labels}")
        inputs = [f"source{i}" for i in range(len(segments))]
    output_labels: list[str] = []
    for index, segment in enumerate(segments):
        frame_count = int(segment["out_end_f"]) - int(segment["out_start_f"])
        sample_count = frame_count * _SAMPLES_PER_FRAME
        filters = [
            f"atrim=start={float(segment['raw_start_s']):.9f}:end={float(segment['raw_end_s']):.9f}",
            "asetpts=PTS-STARTPTS",
            "aresample=48000:first_pts=0",
            "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo",
            f"apad=whole_len={sample_count}",
            f"atrim=end_sample={sample_count}",
        ]
        if index > 0:
            filters.append(f"afade=t=in:ss=0:ns={min(_FADE_SAMPLES, sample_count)}")
        if index + 1 < len(segments):
            fade_samples = min(_FADE_SAMPLES, sample_count)
            filters.append(f"afade=t=out:ss={sample_count - fade_samples}:ns={fade_samples}")
        output_labels.append(f"segment{index}")
        chains.append(f"[{inputs[index]}]{','.join(filters)}[segment{index}]")
    if len(output_labels) == 1:
        chains.append(f"[{output_labels[0]}]anull[outa]")
    else:
        joined = "".join(f"[{label}]" for label in output_labels)
        chains.append(f"{joined}concat=n={len(output_labels)}:v=0:a=1[outa]")
    return ";".join(chains)


def _render_silence(path: Path, sample_count: int) -> None:
    proc.ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-af",
            f"atrim=end_sample={sample_count}",
            "-c:a",
            "pcm_s24le",
            "-ar",
            "48000",
            "-ac",
            "2",
            path,
        ]
    )


def _audio_samples(path: Path) -> int:
    data = proc.ffprobe_json(path, entries="stream=codec_type,sample_rate,duration_ts,time_base")
    streams = [item for item in data.get("streams", []) if item.get("codec_type") == "audio"]
    if len(streams) != 1:
        raise ValueError(f"expected one audio stream in {path}")
    stream = streams[0]
    rate = int(stream.get("sample_rate", 0))
    if rate != _SAMPLE_RATE:
        raise ValueError(f"audio sample rate is {rate}; expected {_SAMPLE_RATE}")
    duration_ts = stream.get("duration_ts")
    time_base = stream.get("time_base")
    if duration_ts is None or not isinstance(time_base, str) or "/" not in time_base:
        raise ValueError("audio stream has no exact duration")
    numerator, denominator = (int(item) for item in time_base.split("/", 1))
    return int(round(int(duration_ts) * numerator / denominator * rate))


def _measure_loudness(path: Path) -> tuple[float, float]:
    result = proc.ffmpeg(
        [
            "-loglevel",
            "info",
            "-i",
            path,
            "-af",
            "loudnorm=I=-14:TP=-1:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    stats = _loudnorm_stats(result.stderr)
    return _finite_stat(stats, "input_i"), _finite_stat(stats, "input_tp")


def _correct_short_program_loudness(path: Path, sample_count: int) -> tuple[float, float]:
    """Correct loudnorm's known short/sparse-program miss against a fresh measurement."""
    measured_i, measured_tp = _measure_loudness(path)
    correction_path = path.with_name(".audio-corrected.wav")
    best_path = path.with_name(".audio-best.wav")

    def render_gain(gain: float, *, limit: bool) -> tuple[float, float]:
        filters = [f"volume={gain:.6f}dB"]
        if limit:
            # Conservative sample ceiling leaves room for inter-sample peaks.
            filters.append(
                "alimiter=limit=0.70:attack=5:release=50:level=false:latency=true"
            )
        filters.extend(["aresample=48000", f"apad=whole_len={sample_count}", f"atrim=end_sample={sample_count}"])
        proc.ffmpeg(
            [
                "-loglevel",
                "error",
                "-i",
                path,
                "-af",
                ",".join(filters),
                "-c:a",
                "pcm_s24le",
                "-ar",
                "48000",
                "-ac",
                "2",
                correction_path,
            ]
        )
        return _measure_loudness(correction_path)

    if abs(measured_i + 14.0) <= 0.1 and measured_tp <= -1.0:
        return measured_i, measured_tp

    direct_gain = -14.0 - measured_i
    if measured_tp + direct_gain <= -1.1:
        corrected_i, corrected_tp = render_gain(direct_gain, limit=False)
        os.replace(correction_path, path)
        if abs(corrected_i + 14.0) <= 0.5 and corrected_tp <= -1.0:
            return corrected_i, corrected_tp
        measured_i, measured_tp = corrected_i, corrected_tp

    # A short isolated hit can make loudnorm's dynamic pass miss by several LU.
    # Search a deterministic gain into a true-peak-safe limiter using the same
    # second-pass output as the source for every trial.
    low_gain = -14.0 - measured_i
    high_gain = max(low_gain + 12.0, 12.0)
    best: tuple[float, float, float] | None = None
    for _ in range(4):
        candidate_i, candidate_tp = render_gain(high_gain, limit=True)
        if candidate_tp <= -1.0 and (best is None or abs(candidate_i + 14.0) < abs(best[0] + 14.0)):
            best = (candidate_i, candidate_tp, high_gain)
            shutil.copyfile(correction_path, best_path)
        if candidate_i >= -14.0:
            break
        low_gain = high_gain
        high_gain += 12.0
    for _ in range(9):
        gain = (low_gain + high_gain) / 2.0
        candidate_i, candidate_tp = render_gain(gain, limit=True)
        if candidate_tp <= -1.0 and (best is None or abs(candidate_i + 14.0) < abs(best[0] + 14.0)):
            best = (candidate_i, candidate_tp, gain)
            shutil.copyfile(correction_path, best_path)
        if candidate_i < -14.0:
            low_gain = gain
        else:
            high_gain = gain

    correction_path.unlink(missing_ok=True)
    if best is None or abs(best[0] + 14.0) > 0.5:
        best_path.unlink(missing_ok=True)
        raise ValueError(
            f"normalized audio measured {measured_i:.2f} LUFS / {measured_tp:.2f} dBTP"
        )
    os.replace(best_path, path)
    return best[0], best[1]


def render_audio(timeline: dict, raw_video: Path, out_dir: Path) -> Path:
    """Cut, cross-fade, and normalize timeline audio to a 48 kHz stereo WAV."""
    _validate_timeline(timeline)
    raw_video = Path(raw_video)
    out_dir = Path(out_dir)
    if not raw_video.is_file():
        raise ValueError(f"raw video does not exist: {raw_video}")
    out_dir.mkdir(parents=True, exist_ok=True)
    output = out_dir / "audio.wav"
    temporary_output = out_dir / ".audio.wav.tmp.wav"
    cut_path = out_dir / ".audio-cut.wav"
    expected_samples = int(timeline["output"]["frames"]) * _SAMPLES_PER_FRAME
    log = _read_log(out_dir)
    started = time.perf_counter()

    if not bool(timeline["raw"].get("has_audio")):
        _render_silence(temporary_output, expected_samples)
        measured_lufs: float | None = None
        measured_peak: float | None = None
        if "raw video has no audio; rendered silence" not in log["warnings"]:
            log["warnings"].append("raw video has no audio; rendered silence")
    else:
        proc.ffmpeg(
            [
                "-loglevel",
                "error",
                "-i",
                raw_video,
                "-filter_complex",
                _audio_filter(timeline),
                "-map",
                "[outa]",
                "-c:a",
                "pcm_f32le",
                "-ar",
                "48000",
                "-ac",
                "2",
                cut_path,
            ]
        )
        measure_started = time.perf_counter()
        first = proc.ffmpeg(
            [
                "-loglevel",
                "info",
                "-i",
                cut_path,
                "-af",
                "loudnorm=I=-14:TP=-1:LRA=11:print_format=json",
                "-f",
                "null",
                "-",
            ]
        )
        stats = _loudnorm_stats(first.stderr)
        log["stage_wall_s"]["audio_measure"] = round(time.perf_counter() - measure_started, 3)
        measured_i = _finite_stat(stats, "input_i")
        measured_tp = _finite_stat(stats, "input_tp")
        measured_lra = _finite_stat(stats, "input_lra")
        measured_thresh = _finite_stat(stats, "input_thresh")
        offset = _finite_stat(stats, "target_offset")
        normalize = (
            "loudnorm=I=-14:TP=-1:LRA=11:"
            f"measured_I={measured_i}:measured_TP={measured_tp}:"
            f"measured_LRA={measured_lra}:measured_thresh={measured_thresh}:"
            f"offset={offset}:linear=true:print_format=json,"
            f"aresample=48000,apad=whole_len={expected_samples},atrim=end_sample={expected_samples}"
        )
        normalize_started = time.perf_counter()
        second = proc.ffmpeg(
            [
                "-loglevel",
                "info",
                "-i",
                cut_path,
                "-af",
                normalize,
                "-c:a",
                "pcm_s24le",
                "-ar",
                "48000",
                "-ac",
                "2",
                temporary_output,
            ]
        )
        _loudnorm_stats(second.stderr)
        measured_lufs, measured_peak = _correct_short_program_loudness(
            temporary_output, expected_samples
        )
        log["stage_wall_s"]["audio_normalize"] = round(time.perf_counter() - normalize_started, 3)

    actual_samples = _audio_samples(temporary_output)
    if actual_samples != expected_samples:
        temporary_output.unlink(missing_ok=True)
        raise ValueError(f"rendered {actual_samples} audio samples; expected {expected_samples}")
    os.replace(temporary_output, output)
    cut_path.unlink(missing_ok=True)
    log["stage_wall_s"]["audio"] = round(time.perf_counter() - started, 3)
    log["frame_counts"]["audio_samples"] = actual_samples
    log["audio"] = {"lufs_i": measured_lufs, "true_peak_db": measured_peak}
    _write_log(out_dir, log)
    return output

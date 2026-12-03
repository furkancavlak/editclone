"""Frame-exact base-picture rendering and final A/V muxing."""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path
from typing import Any

from editmetry import cache, proc


_CODE_VERSION = "render-base-v3"
_LOG_NAME = "render-base-log.json"
_KEY_NAME = "base.key"
_NVENC_AVAILABLE: bool | None = None


def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def _integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _validate_timeline(timeline: dict) -> None:
    if not isinstance(timeline, dict) or timeline.get("schema") != "editmetry.timeline/v1":
        raise ValueError("timeline must have schema editmetry.timeline/v1")
    raw = timeline.get("raw")
    output = timeline.get("output")
    crop = timeline.get("crop")
    segments = timeline.get("segments")
    events = timeline.get("events", [])
    if not isinstance(raw, dict) or not isinstance(output, dict) or not isinstance(crop, dict):
        raise ValueError("timeline raw, output, and crop must be objects")
    if not isinstance(segments, list) or not segments:
        raise ValueError("timeline.segments must be a non-empty list")
    if not isinstance(events, list):
        raise ValueError("timeline.events must be a list")
    if (
        _integer(output.get("width"), "output.width") != 1080
        or _integer(output.get("height"), "output.height") != 1920
        or _number(output.get("fps"), "output.fps") != 30.0
    ):
        raise ValueError("output must be 1080x1920 at 30 fps")
    output_frames = _integer(output.get("frames"), "output.frames")
    if output_frames <= 0:
        raise ValueError("output.frames must be positive")
    if _integer(raw.get("width"), "raw.width") <= 0 or _integer(raw.get("height"), "raw.height") <= 0:
        raise ValueError("raw dimensions must be positive")
    if crop.get("mode") != "center":
        raise ValueError("crop.mode must be center")
    x_norm = _number(crop.get("x_norm", 0.5), "crop.x_norm")
    if not 0.0 <= x_norm <= 1.0:
        raise ValueError("crop.x_norm must be between 0 and 1")

    cursor = 0
    seen_ids: set[str] = set()
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            raise ValueError(f"segments[{index}] must be an object")
        segment_id = segment.get("id")
        if not isinstance(segment_id, str) or not segment_id or segment_id in seen_ids:
            raise ValueError(f"segments[{index}].id must be a unique non-empty string")
        seen_ids.add(segment_id)
        out_start = _integer(segment.get("out_start_f"), f"segments[{index}].out_start_f")
        out_end = _integer(segment.get("out_end_f"), f"segments[{index}].out_end_f")
        raw_start = _number(segment.get("raw_start_s"), f"segments[{index}].raw_start_s")
        raw_end = _number(segment.get("raw_end_s"), f"segments[{index}].raw_end_s")
        if out_start != cursor or out_end <= out_start:
            raise ValueError("segments must tile the output with positive lengths")
        if raw_start < 0.0 or raw_end <= raw_start:
            raise ValueError(f"segments[{index}] has an invalid raw range")
        expected_s = (out_end - out_start) / 30.0
        if abs((raw_end - raw_start) - expected_s) > (0.5 / 30.0 + 1e-6):
            raise ValueError(f"segments[{index}] raw and output durations differ by more than half a frame")
        cursor = out_end
    if cursor != output_frames:
        raise ValueError("segments must end at output.frames")

    previous_end = -1
    for index, event in enumerate(events):
        if not isinstance(event, dict) or event.get("track") != "video.transform":
            continue
        event_type = event.get("type")
        if event_type not in {"punch_in", "slow_push"}:
            continue
        start = _integer(event.get("out_start_f"), f"events[{index}].out_start_f")
        end = _integer(event.get("out_end_f"), f"events[{index}].out_end_f")
        if start < 0 or end <= start or end > output_frames:
            raise ValueError(f"events[{index}] has an invalid output range")
        if start < previous_end:
            raise ValueError("video.transform events must not overlap")
        params = event.get("params")
        if not isinstance(params, dict):
            raise ValueError(f"events[{index}].params must be an object")
        scale = _number(params.get("scale"), f"events[{index}].params.scale")
        limit = 1.5 if event_type == "punch_in" else 1.2
        if not 1.02 <= scale <= limit:
            raise ValueError(f"events[{index}].params.scale is out of range")
        anchor = params.get("anchor_norm", [0.5, 0.42])
        if (
            not isinstance(anchor, list)
            or len(anchor) != 2
            or any(not 0.0 <= _number(item, f"events[{index}].params.anchor_norm") <= 1.0 for item in anchor)
        ):
            raise ValueError(f"events[{index}].params.anchor_norm must contain two normalized numbers")
        if event_type == "punch_in":
            ramp = _integer(params.get("ramp_f"), f"events[{index}].params.ramp_f")
            if not 3 <= ramp <= 15 or ramp > end - start:
                raise ValueError(f"events[{index}].params.ramp_f is invalid")
        previous_end = end


def _json_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _validate_log(log: dict) -> None:
    """Validate the lane-local log until a shared schema is added."""
    if log.get("schema") != "editmetry.render-base-log/v1":
        raise ValueError("render base log has an invalid schema marker")
    if not isinstance(log.get("encoder"), (str, type(None))):
        raise ValueError("render base log encoder must be a string or null")
    if not isinstance(log.get("stage_wall_s"), dict) or any(
        not _json_number(value) or value < 0 for value in log["stage_wall_s"].values()
    ):
        raise ValueError("render base log stage_wall_s must contain non-negative numbers")
    if not isinstance(log.get("frame_counts"), dict):
        raise ValueError("render base log frame_counts must be an object")
    if not isinstance(log.get("audio"), dict):
        raise ValueError("render base log audio must be an object")
    if not isinstance(log.get("warnings"), list) or any(not isinstance(item, str) for item in log["warnings"]):
        raise ValueError("render base log warnings must be strings")
    if not isinstance(log.get("cache_hit"), bool):
        raise ValueError("render base log cache_hit must be boolean")


def _blank_log() -> dict[str, Any]:
    return {
        "schema": "editmetry.render-base-log/v1",
        "encoder": None,
        "stage_wall_s": {},
        "frame_counts": {},
        "audio": {"lufs_i": None, "true_peak_db": None},
        "warnings": [],
        "cache_hit": False,
    }


def _read_log(out_dir: Path) -> dict[str, Any]:
    path = out_dir / _LOG_NAME
    if not path.is_file():
        return _blank_log()
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        _validate_log(value)
        return value
    except (OSError, json.JSONDecodeError, ValueError):
        return _blank_log()


def _write_log(out_dir: Path, log: dict[str, Any]) -> None:
    _validate_log(log)
    path = out_dir / _LOG_NAME
    temporary = out_dir / f".{_LOG_NAME}.tmp"
    temporary.write_text(
        json.dumps(log, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


def _video_stream(path: Path) -> dict[str, Any]:
    data = proc.ffprobe_json(
        path,
        entries="stream=codec_name,codec_type,pix_fmt,width,height,r_frame_rate,avg_frame_rate,nb_frames,duration:format=duration",
    )
    streams = [item for item in data.get("streams", []) if item.get("codec_type") == "video"]
    if len(streams) != 1:
        raise ValueError(f"expected one video stream in {path}")
    return streams[0]


def _stream_frames(stream: dict[str, Any]) -> int:
    text = stream.get("nb_frames")
    try:
        return int(text)
    except (TypeError, ValueError):
        duration = _number(stream.get("duration"), "video stream duration")
        return int(round(duration * 30.0))


def _detect_nvenc() -> bool:
    global _NVENC_AVAILABLE
    if _NVENC_AVAILABLE is None:
        result = proc.ffmpeg(
            [
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=64x64:r=1:d=1",
                "-frames:v",
                "1",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            timeout=30,
            check=False,
        )
        _NVENC_AVAILABLE = result.returncode == 0
    return _NVENC_AVAILABLE


def _escape(expression: str) -> str:
    return expression.replace(",", r"\,")


def _transform_expressions(events: list[dict]) -> tuple[str, str, str]:
    # FFmpeg's frame-evaluated scale expression starts ``n`` at one after this
    # concat/settb graph, while timeline frames are zero-based.
    frame = "(n-1)"
    scale_expression = "1"
    x_expression = "0.5"
    y_expression = "0.5"
    transforms = [
        item
        for item in events
        if item.get("track") == "video.transform" and item.get("type") in {"punch_in", "slow_push"}
    ]
    for event in reversed(transforms):
        start = int(event["out_start_f"])
        end = int(event["out_end_f"])
        params = event["params"]
        target = float(params["scale"])
        if event["type"] == "punch_in":
            ramp = int(params["ramp_f"])
            denominator = max(ramp - 1, 1)
            progress = f"({frame}-{start})/{denominator}"
            ease = f"1-pow(1-({progress}),3)"
            active_scale = f"if(lt({frame},{start + ramp}),1+{target - 1:.12g}*({ease}),{target:.12g})"
        else:
            denominator = max(end - start - 1, 1)
            active_scale = f"1+{target - 1:.12g}*({frame}-{start})/{denominator}"
        scale_expression = f"if(between({frame},{start},{end - 1}),{active_scale},{scale_expression})"
        anchor = params.get("anchor_norm", [0.5, 0.42])
        x_expression = f"if(between({frame},{start},{end - 1}),{float(anchor[0]):.12g},{x_expression})"
        y_expression = f"if(between({frame},{start},{end - 1}),{float(anchor[1]):.12g},{y_expression})"
    return tuple(_escape(item) for item in (scale_expression, x_expression, y_expression))


def _crop_geometry(raw_width: int, raw_height: int, x_norm: float) -> tuple[int, int, int, int]:
    target_ratio = 9.0 / 16.0
    if raw_width / raw_height > target_ratio:
        crop_height = raw_height - raw_height % 2
        crop_width = min(raw_width, int(math.floor(crop_height * target_ratio / 2.0) * 2))
        crop_x = int(round(raw_width * x_norm - crop_width / 2.0))
        crop_x = max(0, min(crop_x, raw_width - crop_width))
        crop_x -= crop_x % 2
        crop_y = max(0, (raw_height - crop_height) // 2)
    else:
        crop_width = raw_width - raw_width % 2
        crop_height = min(raw_height, int(math.floor(crop_width / target_ratio / 2.0) * 2))
        crop_x = 0
        crop_y = max(0, (raw_height - crop_height) // 2)
        crop_y -= crop_y % 2
    if crop_width <= 0 or crop_height <= 0:
        raise ValueError("raw dimensions are too small to crop")
    return crop_width, crop_height, crop_x, crop_y


def _video_filter(timeline: dict) -> str:
    segments = timeline["segments"]
    chains: list[str] = []
    labels: list[str] = []
    if len(segments) == 1:
        input_labels = ["0:v:0"]
    else:
        split_labels = "".join(f"[source{i}]" for i in range(len(segments)))
        chains.append(f"[0:v:0]split={len(segments)}{split_labels}")
        input_labels = [f"source{i}" for i in range(len(segments))]
    for index, segment in enumerate(segments):
        frames = int(segment["out_end_f"]) - int(segment["out_start_f"])
        labels.append(f"segment{index}")
        chains.append(
            f"[{input_labels[index]}]"
            f"trim=start={float(segment['raw_start_s']):.9f}:end={float(segment['raw_end_s']):.9f},"
            "setpts=PTS-STARTPTS,"
            "fps=fps=30:round=near:start_time=0,"
            "tpad=stop_mode=clone:stop_duration=0.1,"
            f"trim=end_frame={frames},setpts=PTS-STARTPTS[segment{index}]"
        )
    if len(labels) == 1:
        chains.append(f"[{labels[0]}]settb=expr=1/30,setpts=N[cut]")
    else:
        joined = "".join(f"[{label}]" for label in labels)
        chains.append(f"{joined}concat=n={len(labels)}:v=1:a=0[joined]")
        chains.append("[joined]settb=expr=1/30,setpts=N[cut]")

    raw = timeline["raw"]
    crop = timeline["crop"]
    crop_width, crop_height, crop_x, crop_y = _crop_geometry(
        int(raw["width"]), int(raw["height"]), float(crop.get("x_norm", 0.5))
    )
    scale, anchor_x, anchor_y = _transform_expressions(timeline.get("events", []))
    chains.append(
        f"[cut]crop={crop_width}:{crop_height}:{crop_x}:{crop_y},"
        "scale=1080:1920:flags=lanczos,"
        f"scale=w='ceil(1080*({scale})/2)*2':h='ceil(1920*({scale})/2)*2':eval=frame:flags=lanczos,"
        f"crop=1080:1920:x='(iw-1080)*({anchor_x})':y='(ih-1920)*({anchor_y})',"
        "format=yuv420p[outv]"
    )
    return ";".join(chains)


def _cache_key(timeline: dict, raw_video: Path, draft: bool) -> str:
    transforms = [
        item
        for item in timeline.get("events", [])
        if item.get("track") == "video.transform"
    ]
    return cache.key(
        timeline["segments"],
        transforms,
        timeline["crop"],
        cache.file_sha256(raw_video),
        draft,
        _CODE_VERSION,
    )


def render_base(timeline: dict, raw_video: Path, out_dir: Path, draft: bool = False) -> Path:
    """Render the timeline's picture to ``out_dir/base.mp4`` without audio."""
    _validate_timeline(timeline)
    raw_video = Path(raw_video)
    out_dir = Path(out_dir)
    if not raw_video.is_file():
        raise ValueError(f"raw video does not exist: {raw_video}")
    out_dir.mkdir(parents=True, exist_ok=True)
    output = out_dir / "base.mp4"
    key_path = out_dir / _KEY_NAME
    expected_key = _cache_key(timeline, raw_video, draft)
    if output.is_file() and key_path.is_file() and key_path.read_text(encoding="ascii").strip() == expected_key:
        log = _read_log(out_dir)
        log["cache_hit"] = True
        _write_log(out_dir, log)
        return output

    started = time.perf_counter()
    encoder = "h264_nvenc" if _detect_nvenc() else "libx264"
    command: list[str | os.PathLike] = [
        "-loglevel",
        "error",
        "-i",
        raw_video,
        "-filter_complex",
        _video_filter(timeline),
        "-map",
        "[outv]",
        "-an",
        "-frames:v",
        str(timeline["output"]["frames"]),
        "-c:v",
        encoder,
    ]
    if encoder == "h264_nvenc":
        command.extend(["-preset", "p1" if draft else "p5", "-cq", "28" if draft else "19"])
    elif draft:
        command.extend(["-preset", "veryfast", "-crf", "26"])
    else:
        command.extend(["-crf", "18"])
    temporary = out_dir / ".base.mp4.tmp.mp4"
    command.extend(["-pix_fmt", "yuv420p", "-g", "60", "-movflags", "+faststart", temporary])
    proc.ffmpeg(command)
    stream = _video_stream(temporary)
    actual_frames = _stream_frames(stream)
    expected_frames = int(timeline["output"]["frames"])
    if actual_frames != expected_frames:
        temporary.unlink(missing_ok=True)
        raise ValueError(f"rendered {actual_frames} frames; expected {expected_frames}")
    if (
        stream.get("codec_name") != "h264"
        or stream.get("pix_fmt") != "yuv420p"
        or int(stream.get("width", 0)) != 1080
        or int(stream.get("height", 0)) != 1920
    ):
        temporary.unlink(missing_ok=True)
        raise ValueError("rendered video does not satisfy the H.264 yuv420p 1080x1920 contract")
    os.replace(temporary, output)
    key_path.write_text(expected_key + "\n", encoding="ascii", newline="\n")

    warnings: list[str] = []
    raw = timeline["raw"]
    if int(raw["width"]) < 1080 or int(raw["height"]) < 1920:
        warnings.append("raw video was upscaled to 1080x1920")
    log = _read_log(out_dir)
    log["encoder"] = encoder
    log["stage_wall_s"]["video"] = round(time.perf_counter() - started, 3)
    log["frame_counts"]["expected"] = expected_frames
    log["frame_counts"]["video"] = actual_frames
    log["warnings"] = [item for item in log["warnings"] if item != "raw video was upscaled to 1080x1920"]
    log["warnings"].extend(warnings)
    log["cache_hit"] = False
    _write_log(out_dir, log)
    return output


def _duration(path: Path, stream_type: str) -> float:
    data = proc.ffprobe_json(path, entries="stream=codec_type,duration:format=duration")
    streams = [item for item in data.get("streams", []) if item.get("codec_type") == stream_type]
    if not streams:
        raise ValueError(f"{path} has no {stream_type} stream")
    value = streams[0].get("duration") or data.get("format", {}).get("duration")
    try:
        duration = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{stream_type} duration must be a finite number") from exc
    if not math.isfinite(duration):
        raise ValueError(f"{stream_type} duration must be a finite number")
    return duration


def mux(video: Path, audio: Path | None, out_path: Path) -> Path:
    """Mux H.264 picture and optional audio into a fast-start MP4 container."""
    video = Path(video)
    out_path = Path(out_path)
    if not video.is_file():
        raise ValueError(f"video does not exist: {video}")
    audio_path = Path(audio) if audio is not None else None
    if audio_path is not None and not audio_path.is_file():
        raise ValueError(f"audio does not exist: {audio_path}")
    if audio_path is not None:
        difference = abs(_duration(video, "video") - _duration(audio_path, "audio"))
        if difference > 1.0 / 30.0 + 1e-6:
            raise ValueError(f"audio and video differ by {difference:.6f} s (more than one frame)")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = out_path.with_name(f".{out_path.name}.tmp.mp4")
    command: list[str | os.PathLike] = ["-loglevel", "error", "-i", video]
    if audio_path is None:
        command.extend(["-map", "0:v:0", "-c:v", "copy", "-an"])
    else:
        command.extend(
            [
                "-i",
                audio_path,
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-ac",
                "2",
            ]
        )
    started = time.perf_counter()
    command.extend(["-movflags", "+faststart", temporary])
    proc.ffmpeg(command)
    os.replace(temporary, out_path)
    log_dir = video.parent
    if (log_dir / _LOG_NAME).is_file():
        log = _read_log(log_dir)
        log["stage_wall_s"]["mux"] = round(time.perf_counter() - started, 3)
        _write_log(log_dir, log)
    return out_path

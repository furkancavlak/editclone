"""Composite rendered layers and implement the ``editclone render`` command."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from editclone import cache, paths, proc, schema


FPS = 30
MAX_RANGES_PER_PASS = 24


def _fraction(value: object) -> float:
    text = str(value or "0")
    if "/" in text:
        numerator, denominator = text.split("/", 1)
        return float(numerator) / float(denominator)
    return float(text)


def _video_info(path: Path) -> dict[str, Any]:
    payload = proc.ffprobe_json(
        path,
        entries="stream=index,codec_type,width,height,r_frame_rate,avg_frame_rate,nb_frames,duration:format=duration",
    )
    streams = payload.get("streams", [])
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    if not video:
        raise ValueError(f"video stream is missing: {path}")
    fps = _fraction(video.get("avg_frame_rate") or video.get("r_frame_rate"))
    duration = float(video.get("duration") or payload.get("format", {}).get("duration") or 0)
    raw_frames = video.get("nb_frames")
    frames = int(raw_frames) if str(raw_frames).isdigit() else int(round(duration * fps))
    return {
        "width": int(video["width"]),
        "height": int(video["height"]),
        "fps": fps,
        "frames": frames,
        "duration_s": frames / fps,
        "has_audio": any(item.get("codec_type") == "audio" for item in streams),
    }


@lru_cache(maxsize=1)
def _select_encoder() -> str:
    ffmpeg = proc.tool("ffmpeg")
    listed = proc.run([ffmpeg, "-hide_banner", "-encoders"], timeout=30)
    if "h264_nvenc" not in listed.stdout:
        return "libx264"
    probe = proc.ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=size=64x64:rate=1",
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
    return "h264_nvenc" if probe.returncode == 0 else "libx264"


def _encoder_args(encoder: str, draft: bool) -> list[str]:
    if encoder == "h264_nvenc":
        return ["-c:v", encoder, "-preset", "p3" if draft else "p5", "-cq", "25" if draft else "18"]
    return ["-c:v", "libx264", "-preset", "ultrafast" if draft else "veryfast", "-crf", "25" if draft else "18"]


def _piece_pattern(piece: dict) -> Path:
    directory = piece.get("dir", piece.get("path"))
    if directory is None:
        raise ValueError("overlay piece must have a dir or path")
    return Path(directory) / str(piece.get("pattern", "frame_%06d.png"))


def _run_composite_pass(
    base_video: Path,
    pieces: list[dict],
    out_path: Path,
    frames: int,
    encoder: str,
    draft: bool,
    audio_source: Path | None,
) -> None:
    args: list[str | os.PathLike] = ["-loglevel", "error", "-i", base_video]
    for piece in pieces:
        args.extend(
            [
                "-framerate",
                str(FPS),
                "-start_number",
                "1",
                "-itsoffset",
                f"{int(piece['start_f']) / FPS:.6f}",
                "-i",
                _piece_pattern(piece),
            ]
        )
    audio_index: int | None = None
    if audio_source is not None:
        audio_index = 1 + len(pieces)
        args.extend(["-i", audio_source])

    current = "[0:v]"
    filters: list[str] = []
    for index, piece in enumerate(pieces, 1):
        output = f"[ov{index}]"
        start_s = int(piece["start_f"]) / FPS
        end_s = int(piece["end_f"]) / FPS
        filters.append(
            f"{current}[{index}:v]overlay=format=rgb:eof_action=pass:shortest=0:"
            f"enable='between(t,{start_s:.6f},{end_s - 0.5 / FPS:.6f})'{output}"
        )
        current = output
    filters.append(f"{current}format=yuv420p[outv]")
    args.extend(["-filter_complex", ";".join(filters), "-map", "[outv]"])
    if audio_index is not None:
        args.extend(["-map", f"{audio_index}:a:0", "-c:a", "aac", "-b:a", "192k"])
    else:
        args.append("-an")
    args.extend(
        [
            *_encoder_args(encoder, draft),
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(FPS),
            "-fps_mode",
            "cfr",
            "-frames:v",
            str(frames),
            "-t",
            f"{frames / FPS:.6f}",
            "-movflags",
            "+faststart",
            out_path,
        ]
    )
    proc.ffmpeg(args, timeout=1800)


def composite(
    base_video: Path,
    pieces: list[dict],
    audio: Path | None,
    out_path: Path,
    draft: bool = False,
) -> Path:
    """Overlay transparent PNG ranges and mux audio while preserving base frames."""
    base_video = Path(base_video)
    out_path = Path(out_path)
    if not base_video.is_file():
        raise ValueError(f"base video does not exist: {base_video}")
    for piece in pieces:
        if int(piece["end_f"]) <= int(piece["start_f"]):
            raise ValueError("overlay piece end_f must be after start_f")
        if not _piece_pattern(piece).parent.is_dir():
            raise ValueError(f"overlay piece directory does not exist: {_piece_pattern(piece).parent}")
    if audio is not None and not Path(audio).is_file():
        raise ValueError(f"audio file does not exist: {audio}")

    info = _video_info(base_video)
    if abs(info["fps"] - FPS) > 0.01:
        raise ValueError(f"base video must be 30 fps, got {info['fps']:.3f}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    encoder = _select_encoder()
    audio_source = Path(audio) if audio is not None else (base_video if info["has_audio"] else None)
    groups = [pieces[index : index + MAX_RANGES_PER_PASS] for index in range(0, len(pieces), MAX_RANGES_PER_PASS)] or [[]]

    with tempfile.TemporaryDirectory(prefix="editclone-compose-", dir=out_path.parent) as temp_name:
        current = base_video
        for index, group in enumerate(groups):
            final = index == len(groups) - 1
            target = out_path if final else Path(temp_name) / f"pass-{index + 1:02d}.mp4"
            _run_composite_pass(
                current,
                group,
                target,
                info["frames"],
                encoder,
                draft,
                audio_source if final else None,
            )
            current = target

    final_info = _video_info(out_path)
    if final_info["frames"] != info["frames"]:
        raise ValueError(
            f"composite frame count changed: expected {info['frames']}, got {final_info['frames']}"
        )
    return out_path


def _srt_time(frame: int) -> str:
    milliseconds = (int(frame) * 1000 + FPS // 2) // FPS
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _turkish_upper(text: str) -> str:
    return text.translate(str.maketrans({"i": "İ", "ı": "I"})).upper()


def write_srt(timeline: dict, out_path: Path) -> Path:
    """Write one UTF-8 SubRip cue for every compiled caption group."""
    captions = timeline.get("captions", [])
    blocks: list[str] = []
    for index, group in enumerate(captions, 1):
        text = " ".join(str(word["text"]) for word in group.get("words", []))
        if group.get("style", {}).get("case") == "upper":
            text = _turkish_upper(text)
        blocks.append(
            f"{index}\n{_srt_time(group['out_start_f'])} --> {_srt_time(group['out_end_f'])}\n{text}"
        )
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8", newline="\n")
    return out_path


def _load_json(path: Path, schema_name: str) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {path}: {exc}") from exc
    failures = schema.errors(value, schema_name)
    if failures:
        raise ValueError("\n".join(failures[:10]))
    return value


def _resolve_from(document: Path, value: str) -> Path:
    candidate = Path(value)
    return candidate if candidate.is_absolute() else document.parent / candidate


def _raw_info(raw_video: Path, raw_sha256: str) -> dict:
    info = _video_info(raw_video)
    return {
        "path": str(raw_video),
        "sha256": raw_sha256 or cache.file_sha256(raw_video),
        "duration_s": round(info["duration_s"], 3),
        "fps": info["fps"],
        "width": info["width"],
        "height": info["height"],
        "frames": info["frames"],
        "has_audio": info["has_audio"],
    }


def _write_render_log(path: Path, value: dict) -> None:
    required = {"schema", "timeline", "stages", "cache", "encoder", "warnings"}
    if set(value) != required or value["schema"] != "editmetry.render-log/v1":
        raise ValueError("invalid render log structure")
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def render(
    plan_path: Path,
    out_dir: Path,
    overlay: bool = True,
    draft: bool = False,
) -> Path:
    """Compile a plan and render ``final.mp4``, SRT captions and a render log."""
    plan_path = Path(plan_path)
    if not plan_path.is_file():
        raise FileNotFoundError(plan_path)
    out_dir = paths.ensure_dir(out_dir)
    plan = _load_json(plan_path, "edit-plan")
    source = plan["source"]
    words_path = _resolve_from(plan_path, source["words_file"])
    words_document = _load_json(words_path, "words")
    words = words_document["words"]
    raw_video = _resolve_from(plan_path, source["raw_path"])
    if not raw_video.is_file():
        raise FileNotFoundError(raw_video)

    from editclone.plan.compile import compile as compile_plan
    from editclone.render.audio import render_audio
    from editclone.render.base import render_base
    from editclone.render.overlay import render_overlay

    stages: dict[str, dict[str, float]] = {}
    started = time.perf_counter()
    timeline = compile_plan(plan, words, _raw_info(raw_video, source.get("raw_sha256", "")))
    stages["compile"] = {"wall_s": round(time.perf_counter() - started, 3)}

    started = time.perf_counter()
    base_path = render_base(timeline, raw_video, out_dir, draft=draft)
    stages["base"] = {"wall_s": round(time.perf_counter() - started, 3)}

    started = time.perf_counter()
    audio_path = render_audio(timeline, raw_video, out_dir)
    stages["audio"] = {"wall_s": round(time.perf_counter() - started, 3)}

    pieces: list[dict] = []
    warnings: list[str] = []
    if overlay:
        started = time.perf_counter()
        pieces = render_overlay(timeline, words, out_dir / "overlay")
        stages["overlay"] = {"wall_s": round(time.perf_counter() - started, 3)}
    elif timeline.get("captions"):
        warnings.append("overlay_disabled")

    started = time.perf_counter()
    final_path = composite(base_path, pieces, audio_path, out_dir / "final.mp4", draft=draft)
    stages["composite"] = {"wall_s": round(time.perf_counter() - started, 3)}
    write_srt(timeline, out_dir / "captions.srt")
    _write_render_log(
        out_dir / "render-log.json",
        {
            "schema": "editmetry.render-log/v1",
            "timeline": timeline,
            "stages": stages,
            "cache": {
                "overlay_ranges": len(pieces),
                "hits": sum(bool(piece.get("cached")) for piece in pieces),
            },
            "encoder": _select_encoder(),
            "warnings": warnings,
        },
    )
    return final_path


def main(args: Any) -> int:
    """CLI entry point for ``editclone render``."""
    plan_path = Path(args.plan_json)
    if not plan_path.is_file():
        sys.stderr.write(
            f"editclone: plan file does not exist: {plan_path} / plan dosyası bulunamadı: {plan_path}\n"
        )
        return 2
    render(plan_path, Path(args.out), overlay=not bool(args.no_overlay), draft=bool(args.draft))
    return 0

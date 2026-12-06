"""Assemble all available measurements into validated JSON documents."""
from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.metadata
import json
import os
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

from editclone import proc, schema
from editclone.measure import audio as audio_measure
from editclone.measure import speech as speech_measure


def _ratio(value: object) -> float:
    try:
        text = str(value)
        return float(Fraction(text)) if text and text != "0/0" else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _probe(video: Path) -> tuple[dict[str, Any], bool]:
    result = proc.run(
        [
            proc.tool("ffprobe"),
            "-v",
            "error",
            "-count_frames",
            "-show_entries",
            "stream=codec_type,width,height,r_frame_rate,avg_frame_rate,duration,nb_frames,nb_read_frames:format=duration",
            "-of",
            "json",
            video,
        ],
        timeout=300,
    )
    info = json.loads(result.stdout)
    streams = info.get("streams", [])
    try:
        video_stream = next(stream for stream in streams if stream.get("codec_type") == "video")
    except StopIteration as error:
        raise ValueError(f"input has no video stream: {video}") from error
    avg_fps = _ratio(video_stream.get("avg_frame_rate"))
    real_fps = _ratio(video_stream.get("r_frame_rate"))
    fps = avg_fps or real_fps
    if fps <= 0:
        raise ValueError(f"input has no usable frame rate: {video}")
    duration = float(video_stream.get("duration") or info.get("format", {}).get("duration") or 0.0)
    frame_value = video_stream.get("nb_read_frames") or video_stream.get("nb_frames")
    frames = int(frame_value) if frame_value not in (None, "N/A") else int(round(duration * fps))
    if frames <= 0:
        raise ValueError(f"input has no readable video frames: {video}")
    has_audio = any(stream.get("codec_type") == "audio" for stream in streams)
    source = {
        "path": os.fspath(video.resolve()),
        "sha256": _sha256(video),
        "duration_s": round(duration or frames / fps, 3),
        "fps": round(fps, 6),
        "width": int(video_stream["width"]),
        "height": int(video_stream["height"]),
        "frames": frames,
        "has_audio": has_audio,
    }
    variable = bool(avg_fps and real_fps and abs(avg_fps - real_fps) > 1e-3)
    return source, variable


def _optional_module(name: str) -> Any | None:
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as error:
        if error.name == name:
            return None
        raise


def _version(distribution: str) -> str:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _picture_measurements(video: Path, source: dict, words: list[dict]) -> tuple[list, list, list, list, dict]:
    methods: dict[str, str] = {}
    shots_module = _optional_module("editclone.measure.shots")
    if shots_module is None:
        shots = [{"i": 0, "start_f": 0, "end_f": source["frames"], "conf": 0.0}]
        methods["shots"] = "missing"
    else:
        shots = shots_module.detect(video, source)
        methods["shots"] = f"scenedetect {_version('scenedetect')}"

    motion_module = _optional_module("editclone.measure.motion")
    if motion_module is None:
        motion = []
        methods["motion"] = "missing"
    else:
        motion = motion_module.detect(video, shots, source)
        methods["motion"] = "opencv"

    text_module = _optional_module("editclone.measure.text")
    if text_module is None:
        text = []
        caption_groups = []
        methods["text"] = "missing"
    else:
        text = text_module.detect(video, shots, source)
        caption_fn = getattr(text_module, "caption_groups", None)
        caption_groups = caption_fn(text, words, source) if callable(caption_fn) and words else []
        methods["text"] = "opencv"
    return shots, motion, text, caption_groups, methods


def _warning(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _json_bytes(document: dict) -> bytes:
    return (json.dumps(document, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def measure(video: Path, out_dir: Path, lang: str = "auto", speech: bool = True) -> Path:
    """Measure *video*, validate both documents and return ``measure.json``."""
    video = Path(video)
    out_dir = Path(out_dir)
    if not video.is_file():
        raise ValueError(f"measure input does not exist: {video}")
    source, variable = _probe(video)
    warnings: list[dict[str, str]] = []
    if variable:
        warnings.append(_warning("variable_frame_rate", "Average and nominal frame rates differ."))
    if source["width"] > source["height"]:
        warnings.append(_warning("landscape", "Source video is landscape."))
    if min(source["width"], source["height"]) < 720:
        warnings.append(_warning("low_resolution", "Source short side is below 720 pixels."))
    if source["duration_s"] < 5.0:
        warnings.append(_warning("short_video", "Source video is shorter than 5 seconds."))
    if not source["has_audio"]:
        warnings.append(_warning("no_audio", "Source has no audio stream."))

    transcription = None
    if speech and source["has_audio"]:
        transcription = speech_measure.transcribe(video, lang=lang)
    if speech and transcription is None:
        warnings.append(_warning("no_speech", "No usable speech was found."))

    words = transcription["words"] if transcription else []
    shots, motion, text, caption_groups, methods = _picture_measurements(video, source, words)
    measured_audio = audio_measure.analyze(video) if source["has_audio"] else None
    methods["speech"] = transcription["model"] + " " + transcription["device"] if transcription else "none"
    methods["audio"] = f"ffmpeg loudnorm + librosa {_version('librosa')}" if measured_audio else "none"

    speech_document = None
    words_document = None
    if transcription:
        speech_document = {
            "language": transcription["language"],
            **speech_measure.speech_stats(words, source["duration_s"]),
        }
        words_document = {
            "schema": "editmetry.words/v1",
            "source_sha256": source["sha256"],
            "language": transcription["language"],
            "model": transcription["model"],
            "words": words,
        }

    document = {
        "schema": "editmetry.measure/v1",
        "source": source,
        "shots": shots,
        "motion": motion,
        "text": text,
        "speech": speech_document,
        "words_file": "words.json" if words_document else None,
        "audio": measured_audio,
        "caption_groups": caption_groups,
        "method": methods,
        "warnings": warnings,
    }
    document_errors = schema.errors(document, "measure")
    words_errors = schema.errors(words_document, "words") if words_document else []
    if document_errors or words_errors:
        raise ValueError("invalid measurement JSON: " + "; ".join([*document_errors, *words_errors][:10]))

    out_dir.mkdir(parents=True, exist_ok=True)
    measure_path = out_dir / "measure.json"
    if words_document:
        (out_dir / "words.json").write_bytes(_json_bytes(words_document))
    measure_path.write_bytes(_json_bytes(document))
    return measure_path


def main(args: argparse.Namespace) -> int:
    """CLI implementation for ``editclone measure``."""
    video = Path(args.video)
    if not video.is_file():
        print(f"editclone: input file not found: {video} / girdi dosyası bulunamadı: {video}", file=sys.stderr)
        return 2
    try:
        result = measure(video, Path(args.out), lang=args.lang, speech=not args.no_speech)
    except (ValueError, proc.ProcError, proc.ToolMissing, OSError) as error:
        print(f"editclone: measure failed: {error} / ölçüm başarısız: {error}", file=sys.stderr)
        return 2
    print(result)
    return 0

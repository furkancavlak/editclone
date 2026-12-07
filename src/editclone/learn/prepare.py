"""Turn a reference video into the frame-complete watcher work folder."""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from editclone import proc, schema
from editclone.learn import coverage, tiles
from editclone.measure.bundle import measure


def _json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"JSON document is not an object: {path}")
    return value


def _json_bytes(document: dict[str, Any]) -> bytes:
    return (json.dumps(document, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def _write_jpeg(path: Path, image: np.ndarray, quality: int = 90) -> None:
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError(f"could not encode JPEG: {path}")
    path.write_bytes(encoded.tobytes())


def _read_frame(stream: Any, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        block = stream.read(remaining)
        if not block:
            break
        chunks.append(block)
        remaining -= len(block)
    return b"".join(chunks)


def _flush_sheet(
    directory: Path,
    prefix: str,
    number: int,
    pictures: list[np.ndarray],
    frame_numbers: list[int],
    fps: float,
    layout: dict[str, int],
    *,
    compact: bool,
) -> Path:
    image = tiles.strip(
        pictures,
        frame_numbers,
        fps,
        cols=layout["cols"],
        rows=layout["rows"],
        label_h=layout["label_h"],
        compact=compact,
    )
    digits = 4 if prefix == "o" else 6
    path = directory / f"{prefix}{number:0{digits}d}.jpg"
    _write_jpeg(path, image, tiles.JPEG_QUALITY)
    return path


def _write_images(
    video: Path,
    out_dir: Path,
    source: dict[str, Any],
    layout: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Decode once and write strips, differences and overview sheets."""
    strips_dir = out_dir / "strips"
    diffs_dir = out_dir / "diffs"
    overview_dir = out_dir / "overview"
    for directory in (strips_dir, diffs_dir, overview_dir):
        directory.mkdir(parents=True, exist_ok=True)

    fps = float(source["fps"])
    width, height = int(source["width"]), int(source["height"])
    expected = int(source["frames"])
    frame_bytes = width * height * 3
    command = [
        proc.tool("ffmpeg"),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-i",
        video,
        "-map",
        "0:v:0",
        "-vf",
        f"fps={fps:.12g}",
        "-an",
        "-sn",
        "-dn",
        "-pix_fmt",
        "bgr24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    process = proc.popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdout is not None and process.stderr is not None

    strip_pictures: list[np.ndarray] = []
    diff_pictures: list[np.ndarray] = []
    strip_numbers: list[int] = []
    overview_pictures: list[np.ndarray] = []
    overview_numbers: list[int] = []
    strip_records: list[dict[str, Any]] = []
    overview_records: list[dict[str, Any]] = []
    previous_small: np.ndarray | None = None
    strip_capacity = int(layout["cols"]) * int(layout["rows"])
    overview = layout["overview"]
    overview_capacity = int(overview["cols"]) * int(overview["rows"])
    decoded = 0

    try:
        while True:
            raw = _read_frame(process.stdout, frame_bytes)
            if not raw:
                break
            if len(raw) != frame_bytes:
                raise ValueError(
                    f"decoded partial frame {decoded}: {len(raw)} of {frame_bytes} bytes"
                )
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
            small = tiles.resize_frame(frame, int(layout["tile_w"]), int(layout["tile_h"]))
            difference = tiles.difference_tile(small, previous_small)
            previous_small = small
            overview_small = tiles.resize_frame(
                frame, int(overview["tile_w"]), int(overview["tile_h"])
            )

            strip_pictures.append(small)
            diff_pictures.append(difference)
            strip_numbers.append(decoded)
            overview_pictures.append(overview_small)
            overview_numbers.append(decoded)

            if len(strip_pictures) == strip_capacity:
                number = len(strip_records) + 1
                strip_path = _flush_sheet(
                    strips_dir, "s", number, strip_pictures, strip_numbers, fps, layout, compact=False
                )
                diff_path = _flush_sheet(
                    diffs_dir, "s", number, diff_pictures, strip_numbers, fps, layout, compact=False
                )
                strip_records.append(
                    {
                        "id": strip_path.stem,
                        "start_f": strip_numbers[0],
                        "end_f": strip_numbers[-1] + 1,
                        "image": strip_path.relative_to(out_dir).as_posix(),
                        "diff": diff_path.relative_to(out_dir).as_posix(),
                    }
                )
                strip_pictures, diff_pictures, strip_numbers = [], [], []

            if len(overview_pictures) == overview_capacity:
                number = len(overview_records) + 1
                overview_path = _flush_sheet(
                    overview_dir,
                    "o",
                    number,
                    overview_pictures,
                    overview_numbers,
                    fps,
                    overview,
                    compact=True,
                )
                overview_records.append(
                    {
                        "id": overview_path.stem,
                        "start_f": overview_numbers[0],
                        "end_f": overview_numbers[-1] + 1,
                        "image": overview_path.relative_to(out_dir).as_posix(),
                    }
                )
                overview_pictures, overview_numbers = [], []
            decoded += 1
        stderr = process.stderr.read().decode("utf-8", "replace")
        returncode = process.wait(timeout=300)
    except BaseException:
        process.kill()
        process.wait()
        raise
    if returncode:
        tail = " | ".join(stderr.strip().splitlines()[-6:])
        raise proc.ProcError(command, returncode, tail)
    if decoded != expected:
        raise ValueError(
            f"decoded frame count differs from measure.json: {decoded} != {expected}"
        )

    if strip_pictures:
        number = len(strip_records) + 1
        strip_path = _flush_sheet(
            strips_dir, "s", number, strip_pictures, strip_numbers, fps, layout, compact=False
        )
        diff_path = _flush_sheet(
            diffs_dir, "s", number, diff_pictures, strip_numbers, fps, layout, compact=False
        )
        strip_records.append(
            {
                "id": strip_path.stem,
                "start_f": strip_numbers[0],
                "end_f": strip_numbers[-1] + 1,
                "image": strip_path.relative_to(out_dir).as_posix(),
                "diff": diff_path.relative_to(out_dir).as_posix(),
            }
        )
    if overview_pictures:
        number = len(overview_records) + 1
        overview_path = _flush_sheet(
            overview_dir,
            "o",
            number,
            overview_pictures,
            overview_numbers,
            fps,
            overview,
            compact=True,
        )
        overview_records.append(
            {
                "id": overview_path.stem,
                "start_f": overview_numbers[0],
                "end_f": overview_numbers[-1] + 1,
                "image": overview_path.relative_to(out_dir).as_posix(),
            }
        )
    return strip_records, overview_records


def _cut_frames(measurement: dict[str, Any]) -> list[int]:
    return [int(shot["start_f"]) for shot in measurement.get("shots", [])[1:]]


def _core_boundaries(
    frames: int,
    fps: float,
    chunk_s: float,
    strip_size: int,
    cuts: list[int],
) -> list[int]:
    if chunk_s <= 0:
        raise ValueError("chunk seconds must be positive")
    boundaries = [0]
    target_frames = chunk_s * fps
    tolerance = 1.5 * fps
    while boundaries[-1] + target_frames < frames:
        target = boundaries[-1] + target_frames
        candidates = [cut for cut in cuts if boundaries[-1] < cut < frames and abs(cut - target) <= tolerance]
        chosen = min(candidates, key=lambda cut: (abs(cut - target), cut)) if candidates else int(round(target))
        snapped = (int(chosen) // strip_size) * strip_size
        if snapped <= boundaries[-1]:
            snapped = min(frames, boundaries[-1] + strip_size)
        if frames - snapped < strip_size:
            break
        boundaries.append(snapped)
    boundaries.append(frames)
    return boundaries


def _attention(measurement: dict[str, Any], fps: float) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for cut in _cut_frames(measurement):
        result.append(
            {"kind": "cut", "start_f": cut, "end_f": cut + 1, "source": "measure.shots", "note": ""}
        )
    for item in measurement.get("motion", []):
        result.append(
            {
                "kind": "motion",
                "start_f": int(item["start_f"]),
                "end_f": int(item["end_f"]),
                "source": "measure.motion",
                "note": str(item.get("kind", "")),
            }
        )
    for item in measurement.get("text", []):
        result.append(
            {
                "kind": "text",
                "start_f": int(item["start_f"]),
                "end_f": int(item["end_f"]),
                "source": "measure.text",
                "note": str(item.get("kind", "")),
            }
        )
    audio = measurement.get("audio")
    if isinstance(audio, dict):
        for item in audio.get("sfx_candidates", []):
            frame = max(0, int(round(float(item["t_s"]) * fps)))
            result.append(
                {
                    "kind": "sfx",
                    "start_f": frame,
                    "end_f": frame + 1,
                    "source": "measure.audio",
                    "note": f"strength {float(item['strength']):.3f}",
                }
            )
    return sorted(result, key=lambda item: (item["start_f"], item["kind"], item["end_f"]))


def _word_range(words: list[dict[str, Any]], start_f: int, end_f: int, fps: float) -> list[int] | None:
    overlapping = [
        int(word["i"])
        for word in words
        if float(word["start_s"]) * fps < end_f and float(word["end_s"]) * fps > start_f
    ]
    return [overlapping[0], overlapping[-1]] if overlapping else None


def _chunks(
    measurement: dict[str, Any],
    words: list[dict[str, Any]],
    strips: list[dict[str, Any]],
    chunk_s: float,
    strip_size: int,
) -> list[dict[str, Any]]:
    source = measurement["source"]
    frames, fps = int(source["frames"]), float(source["fps"])
    boundaries = _core_boundaries(frames, fps, chunk_s, strip_size, _cut_frames(measurement))
    hints = _attention(measurement, fps)
    margin = int(math.ceil(fps))
    result: list[dict[str, Any]] = []
    for index, (core_start, core_end) in enumerate(zip(boundaries, boundaries[1:]), 1):
        start_f = max(0, ((core_start - margin) // strip_size) * strip_size)
        end_f = min(frames, math.ceil((core_end + margin) / strip_size) * strip_size)
        strip_ids = [
            item["id"]
            for item in strips
            if int(item["start_f"]) < end_f and int(item["end_f"]) > start_f
        ]
        result.append(
            {
                "id": f"c{index:02d}",
                "core_start_f": core_start,
                "core_end_f": core_end,
                "start_f": start_f,
                "end_f": end_f,
                "strips": strip_ids,
                "words": _word_range(words, start_f, end_f, fps),
                "attention": [item for item in hints if core_start <= item["start_f"] < core_end],
            }
        )
    return result


def prepare(
    video: Path,
    out_dir: Path,
    lang: str = "auto",
    chunk_s: float = 8.0,
    frame_w: int | None = None,
    speech: bool = True,
    watch_mode: str = "standard",
) -> Path:
    """Prepare *video* for watcher agents and return ``prepare.json``."""
    video, out_dir = Path(video), Path(out_dir)
    if not video.is_file():
        raise ValueError(f"prepare input does not exist: {video}")
    if chunk_s <= 0:
        raise ValueError("chunk seconds must be positive")
    if frame_w is not None and frame_w <= 0:
        raise ValueError("frame width must be positive")

    out_dir.mkdir(parents=True, exist_ok=True)
    for directory in ("observations", "zoom"):
        (out_dir / directory).mkdir(parents=True, exist_ok=True)
    measure_path = measure(video, out_dir / "measure", lang=lang, speech=speech)
    measurement = _json(measure_path)
    source = measurement["source"]
    if watch_mode not in ("survey", "standard"):
        raise ValueError("unknown watch mode")
    if watch_mode == "survey" and frame_w is None:
        frame_w = 192
    strip_layout = tiles.strip_layout(int(source["width"]), int(source["height"]), frame_w)
    overview_layout = tiles.overview_layout(int(source["width"]), int(source["height"]))
    layout: dict[str, Any] = {**strip_layout, "overview": overview_layout}
    strips, overview = _write_images(video, out_dir, source, layout)

    words: list[dict[str, Any]] = []
    words_path = out_dir / "measure" / "words.json"
    if words_path.is_file():
        words_doc = _json(words_path)
        words = list(words_doc.get("words", []))
    strip_size = int(layout["cols"]) * int(layout["rows"])
    document = {
        "schema": "editmetry.prepare/v1",
        "source": source,
        "layout": layout,
        "strips": strips,
        "overview": overview,
        "chunks": _chunks(measurement, words, strips, chunk_s, strip_size),
    }
    if watch_mode == "survey":
        document["watch_mode"] = "survey"
    found = schema.errors(document, "prepare")
    if found:
        raise ValueError("invalid prepare JSON: " + "; ".join(found[:10]))
    result = out_dir / "prepare.json"
    if watch_mode == "survey":
        coverage.write_manifest(out_dir, document)
    result.write_bytes(_json_bytes(document))
    return result


def main(args: argparse.Namespace) -> int:
    """CLI implementation for ``editclone prepare``."""
    video = Path(args.video)
    if not video.is_file():
        print(f"editclone: input file not found: {video} / girdi dosyasi bulunamadi: {video}", file=sys.stderr)
        return 2
    try:
        result = prepare(
            video,
            Path(args.out),
            lang=args.lang,
            chunk_s=args.chunk_seconds,
            frame_w=args.frame_width,
            speech=not args.no_speech,
            watch_mode=getattr(args, "watch_mode", "standard"),
        )
    except (ValueError, proc.ProcError, proc.ToolMissing, OSError) as error:
        print(f"editclone: prepare failed: {error} / hazirlama basarisiz: {error}", file=sys.stderr)
        return 2
    print(os.fspath(result))
    if getattr(args, "watch_mode", "standard") == "survey":
        count = _json(result)["source"]["frames"]
        print(f"{count} frames prepared; presentation unverified until the audited passes complete", file=sys.stderr)
    return 0

"""Write labelled native-resolution frame ranges for closer inspection."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import cv2
import numpy as np

from editclone import cache, proc, schema
from editclone.learn import tiles


def _load_prepare(work_dir: Path) -> dict[str, Any]:
    path = work_dir / "prepare.json"
    if not path.is_file():
        raise ValueError(f"prepare.json does not exist: {path}")
    with path.open(encoding="utf-8") as handle:
        document = json.load(handle)
    found = schema.errors(document, "prepare")
    if found:
        raise ValueError("invalid prepare JSON: " + "; ".join(found[:10]))
    return document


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


def _decode_range(video: Path, source: dict[str, Any], start_f: int, end_f: int) -> Iterator[np.ndarray]:
    width, height = int(source["width"]), int(source["height"])
    frame_bytes = width * height * 3
    fps = float(source["fps"])
    select = f"fps={fps:.12g},select=between(n\\,{start_f}\\,{end_f - 1})"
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
        select,
        "-fps_mode:v",
        "passthrough",
        "-an",
        "-sn",
        "-dn",
        "-frames:v",
        str(end_f - start_f),
        "-pix_fmt",
        "bgr24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    process = proc.popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdout is not None and process.stderr is not None
    count = 0
    try:
        while True:
            raw = _read_frame(process.stdout, frame_bytes)
            if not raw:
                break
            if len(raw) != frame_bytes:
                raise ValueError(f"decoded partial frame: {len(raw)} of {frame_bytes} bytes")
            yield np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
            count += 1
        stderr = process.stderr.read().decode("utf-8", "replace")
        returncode = process.wait(timeout=300)
    except BaseException:
        process.kill()
        process.wait()
        raise
    finally:
        process.stdout.close()
        process.stderr.close()
    if returncode:
        raise proc.ProcError(command, returncode, " | ".join(stderr.strip().splitlines()[-6:]))
    expected = end_f - start_f
    if count != expected:
        raise ValueError(f"decoded frame count differs from requested range: {count} != {expected}")


def sheet_base(source: dict, start: int, end: int, roi: tuple | None, width: int | None) -> str:
    key = cache.key(source["sha256"], start, end, roi, width)
    return f"f{start:06d}-{end - 1:06d}-{key}"


def frames(
    work_dir: Path,
    start_f: int,
    end_f: int,
    roi: tuple[float, float, float, float] | None = None,
    width: int | None = None,
    *,
    verify_only: bool = False,
) -> list[Path]:
    """Write labelled frames ``start_f..end_f-1`` and return their sheet paths."""
    work_dir = Path(work_dir)
    document = _load_prepare(work_dir)
    source = document["source"]
    source_frames = int(source["frames"])
    if start_f < 0 or end_f <= start_f or end_f > source_frames:
        raise ValueError(f"frame range must satisfy 0 <= start < end <= {source_frames}")
    if width is not None and width <= 0:
        raise ValueError("width must be positive")
    video = Path(str(source["path"]))
    if not video.is_file():
        raise ValueError(f"source video does not exist: {video}")
    if document.get("watch_mode") == "survey" and cache.file_sha256(video) != source["sha256"]:
        raise ValueError("source video changed since prepare")

    x0, y0, x1, y1 = tiles.crop_box(int(source["width"]), int(source["height"]), roi)
    crop_w, crop_h = x1 - x0, y1 - y0
    tile_w = min(crop_w, width) if width is not None else crop_w
    tile_h = max(1, int(round(crop_h * tile_w / crop_w)))
    label_h = 36
    cols, rows = tiles.zoom_grid(tile_w, tile_h, label_h)
    capacity = cols * rows
    decoded = _decode_range(video, source, start_f, end_f)
    pictures: list[np.ndarray] = []
    numbers: list[int] = []
    output: list[Path] = []
    zoom_dir = work_dir / "zoom"
    if not verify_only:
        zoom_dir.mkdir(parents=True, exist_ok=True)
    base = sheet_base(source, start_f, end_f, roi, width)

    def flush() -> None:
        if not pictures:
            return
        sheet = tiles.strip(
            pictures,
            numbers,
            float(source["fps"]),
            cols=cols,
            rows=rows,
            label_h=label_h,
        )
        path = zoom_dir / f"{base}_{len(output) + 1}.jpg"
        ok, encoded = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            raise ValueError(f"could not encode JPEG: {path}")
        if verify_only:
            if path.read_bytes() != encoded.tobytes():
                raise ValueError(f"close-up does not match source frames: {path.name}")
        else:
            _publish(path, encoded)
        output.append(path)
        pictures.clear()
        numbers.clear()

    with closing(decoded):
        for frame_number, frame in enumerate(decoded, start_f):
            crop = frame[y0:y1, x0:x1]
            if tile_w != crop_w:
                crop = cv2.resize(crop, (tile_w, tile_h), interpolation=cv2.INTER_LANCZOS4)
            else:
                crop = crop.copy()
            pictures.append(crop)
            numbers.append(frame_number)
            if len(pictures) == capacity:
                flush()
    flush()
    return output


def _publish(path: Path, encoded: np.ndarray) -> None:
    # Publish complete JPEGs even if another watcher requests this exact sheet concurrently.
    temp = NamedTemporaryFile(dir=path.parent, delete=False)
    temp_path = Path(temp.name)
    try:
        with temp:
            temp.write(encoded.tobytes())
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def _parse_range(value: str) -> tuple[int, int]:
    try:
        start_text, end_text = value.split("-", 1)
        return int(start_text), int(end_text)
    except (TypeError, ValueError) as error:
        raise ValueError("range must look like A-B with an exclusive end") from error


def _parse_roi(value: str | None) -> tuple[float, float, float, float] | None:
    if value is None:
        return None
    try:
        parts = tuple(float(part) for part in value.split(","))
    except ValueError as error:
        raise ValueError("ROI must look like x,y,w,h") from error
    if len(parts) != 4:
        raise ValueError("ROI must look like x,y,w,h")
    return parts  # type: ignore[return-value]


def main(args: argparse.Namespace) -> int:
    """CLI implementation for ``editclone frames``."""
    try:
        start_f, end_f = _parse_range(args.range)
        roi = _parse_roi(args.roi)
        paths = frames(Path(args.work_dir), start_f, end_f, roi=roi, width=args.width)
    except (ValueError, proc.ProcError, proc.ToolMissing, OSError, json.JSONDecodeError) as error:
        print(f"editclone: frames failed: {error} / kare cikarma basarisiz: {error}", file=sys.stderr)
        return 2
    for path in paths:
        print(os.fspath(path))
    return 0

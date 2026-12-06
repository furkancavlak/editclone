"""Deterministic tile drawing and layout arithmetic for learning images."""
from __future__ import annotations

import math
from typing import Sequence

import cv2
import numpy as np


MAX_SHEET_EDGE = 1568
JPEG_QUALITY = 90


def label_text(f: int, fps: float) -> str:
    """Return the contract label for frame *f*."""
    return f"f {f:06d}  {f / fps:.3f} s"


def _even(value: float) -> int:
    return max(2, int(round(value / 2.0)) * 2)


def strip_layout(width: int, height: int, frame_w: int | None = None) -> dict:
    """Return a contract-compliant strip layout for a source size."""
    if width <= 0 or height <= 0:
        raise ValueError("source dimensions must be positive")
    portrait = height >= width
    requested = frame_w if frame_w is not None else (384 if portrait else 768)
    if requested <= 0:
        raise ValueError("frame width must be positive")
    label_h = 36
    single_tile_limit = min(
        MAX_SHEET_EDGE,
        max(1, int((MAX_SHEET_EDGE - label_h) * width / height)),
    )
    tile_w = min(width, requested, single_tile_limit)
    tile_h = _even(height * tile_w / width)
    while tile_w > 1 and tile_h + label_h > MAX_SHEET_EDGE:
        tile_w -= 1
        tile_h = _even(height * tile_w / width)
    preferred_cols, preferred_rows = ((4, 1) if portrait else (2, 2))

    cols = min(preferred_cols, max(1, MAX_SHEET_EDGE // tile_w))
    rows = min(preferred_rows, max(1, MAX_SHEET_EDGE // (tile_h + label_h)))
    if tile_w > MAX_SHEET_EDGE or tile_h + label_h > MAX_SHEET_EDGE:
        cols = rows = 1
    return {
        "cols": cols,
        "rows": rows,
        "tile_w": tile_w,
        "tile_h": tile_h,
        "label_h": label_h,
        "strip_w": cols * tile_w,
        "strip_h": rows * (tile_h + label_h),
        "jpeg_quality": JPEG_QUALITY,
    }


def overview_layout(width: int, height: int) -> dict:
    """Return the largest overview grid that fits the contract sheet size."""
    portrait = height >= width
    tile_w = min(width, 96 if portrait else 160)
    tile_h = _even(height * tile_w / width)
    label_h = 14
    cols = max(1, MAX_SHEET_EDGE // tile_w)
    rows = max(1, MAX_SHEET_EDGE // (tile_h + label_h))
    return {
        "tile_w": tile_w,
        "tile_h": tile_h,
        "label_h": label_h,
        "cols": cols,
        "rows": rows,
    }


def resize_frame(frame: np.ndarray, width: int, height: int) -> np.ndarray:
    """Downscale one frame once with Lanczos, without allowing enlargement."""
    source_h, source_w = frame.shape[:2]
    if width > source_w or height > source_h:
        raise ValueError("tiles must not upscale source frames")
    if width == source_w and height == source_h:
        return frame.copy()
    return cv2.resize(frame, (width, height), interpolation=cv2.INTER_LANCZOS4)


def difference_tile(current: np.ndarray, previous: np.ndarray | None) -> np.ndarray:
    """Return the four-times absolute luma difference as a BGR tile."""
    if previous is None:
        return np.zeros_like(current)
    current_gray = cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
    previous_gray = cv2.cvtColor(previous, cv2.COLOR_BGR2GRAY)
    difference = cv2.absdiff(current_gray, previous_gray)
    amplified = np.minimum(difference.astype(np.uint16) * 4, 255).astype(np.uint8)
    return cv2.cvtColor(amplified, cv2.COLOR_GRAY2BGR)


def _draw_label(band: np.ndarray, text: str, label_h: int) -> None:
    scale = max(0.30, label_h / 58.0)
    thickness = 1 if label_h < 30 else 2
    baseline_y = min(label_h - 3, max(10, int(round(label_h * 0.72))))
    cv2.putText(
        band,
        text,
        (3, baseline_y),
        cv2.FONT_HERSHEY_SIMPLEX,
        scale,
        (255, 255, 255),
        thickness,
        cv2.LINE_AA,
    )


def labelled_tile(
    picture: np.ndarray,
    frame_number: int,
    fps: float,
    label_h: int,
    *,
    compact: bool = False,
) -> np.ndarray:
    """Place a black label band above a BGR picture tile."""
    height, width = picture.shape[:2]
    result = np.zeros((height + label_h, width, 3), dtype=np.uint8)
    result[label_h:] = picture
    text = f"{frame_number:06d}" if compact else label_text(frame_number, fps)
    _draw_label(result[:label_h], text, label_h)
    return result


def strip(
    pictures: Sequence[np.ndarray],
    frame_numbers: Sequence[int],
    fps: float,
    *,
    cols: int,
    rows: int,
    label_h: int,
    compact: bool = False,
) -> np.ndarray:
    """Arrange labelled pictures row-major, leaving missing cells fully black."""
    if not pictures or len(pictures) != len(frame_numbers):
        raise ValueError("pictures and frame numbers must be non-empty and equal in length")
    if len(pictures) > cols * rows:
        raise ValueError("too many pictures for strip layout")
    tile_h, tile_w = pictures[0].shape[:2]
    result = np.zeros((rows * (tile_h + label_h), cols * tile_w, 3), dtype=np.uint8)
    for index, (picture, frame_number) in enumerate(zip(pictures, frame_numbers, strict=True)):
        if picture.shape[:2] != (tile_h, tile_w):
            raise ValueError("all pictures in a strip must have the same size")
        row, col = divmod(index, cols)
        y = row * (tile_h + label_h)
        x = col * tile_w
        result[y : y + tile_h + label_h, x : x + tile_w] = labelled_tile(
            picture, frame_number, fps, label_h, compact=compact
        )
    return result


def zoom_grid(tile_w: int, tile_h: int, label_h: int) -> tuple[int, int]:
    """Return a grid that stays within 1568 px, or 1x1 for an oversized tile."""
    if tile_w <= 0 or tile_h <= 0 or label_h <= 0:
        raise ValueError("zoom tile dimensions must be positive")
    cell_h = tile_h + label_h
    if tile_w > MAX_SHEET_EDGE or cell_h > MAX_SHEET_EDGE:
        return 1, 1
    return max(1, MAX_SHEET_EDGE // tile_w), max(1, MAX_SHEET_EDGE // cell_h)


def crop_box(
    width: int,
    height: int,
    roi: tuple[float, float, float, float] | None,
) -> tuple[int, int, int, int]:
    """Convert a normalized ROI into a non-empty, clipped integer crop box."""
    if roi is None:
        return 0, 0, width, height
    x, y, w, h = roi
    if w <= 0 or h <= 0 or min(x, y) < 0 or x + w > 1 or y + h > 1:
        raise ValueError("ROI must be x,y,w,h inside 0..1 with positive size")
    x0 = int(math.floor(x * width + 1e-9))
    y0 = int(math.floor(y * height + 1e-9))
    x1 = int(math.ceil((x + w) * width - 1e-9))
    y1 = int(math.ceil((y + h) * height - 1e-9))
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(width, x1), min(height, y1)
    if x1 <= x0 or y1 <= y0:
        raise ValueError("ROI resolves to an empty crop")
    return x0, y0, x1, y1

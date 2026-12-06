"""Hard-cut detection from sequentially decoded video frames."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


_ANALYSIS_WIDTH = 320
_MIN_CUT_SCORE = 0.055


def _dimensions(info: dict) -> tuple[int, int, int]:
    try:
        width = int(info["width"])
        height = int(info["height"])
        frames = int(info["frames"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("source info needs integer width, height and frames") from exc
    if width <= 0 or height <= 0 or frames <= 0:
        raise ValueError("source width, height and frames must be positive")
    return width, height, frames


def _analysis_gray(frame: np.ndarray) -> np.ndarray:
    height, width = frame.shape[:2]
    target_width = min(width, _ANALYSIS_WIDTH)
    target_height = max(1, round(height * target_width / width))
    small = cv2.resize(frame, (target_width, target_height), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    # Titles and speech captions change without the underlying picture changing.
    # Mask broad, position-based text zones rather than trying to recognize text.
    gray[round(target_height * 0.04) : round(target_height * 0.21)] = 0
    gray[round(target_height * 0.56) : round(target_height * 0.88)] = 0
    return gray


def _read_scores(video: Path, expected_frames: int) -> list[float]:
    capture = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise ValueError(f"could not open video: {video}")
    scores: list[float] = []
    previous: np.ndarray | None = None
    decoded = 0
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            gray = _analysis_gray(frame)
            if previous is not None:
                scores.append(float(np.mean(cv2.absdiff(gray, previous))) / 255.0)
            previous = gray
            decoded += 1
    finally:
        capture.release()
    if decoded != expected_frames:
        raise ValueError(
            f"decoded frame count differs from source info: {decoded} != {expected_frames}"
        )
    return scores


def _cut_frames(scores: list[float]) -> list[tuple[int, float]]:
    if not scores:
        return []
    values = np.asarray(scores, dtype=np.float64)
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    threshold = max(_MIN_CUT_SCORE, median + 10.0 * max(mad, 0.001))
    candidates = [index + 1 for index, score in enumerate(scores) if score >= threshold]

    # A codec can spread one visual discontinuity over adjacent frames. Keep the
    # strongest member of each short cluster so every hard cut has one boundary.
    clustered: list[list[int]] = []
    for frame in candidates:
        if not clustered or frame - clustered[-1][-1] > 2:
            clustered.append([frame])
        else:
            clustered[-1].append(frame)
    result: list[tuple[int, float]] = []
    for cluster in clustered:
        frame = max(cluster, key=lambda item: (scores[item - 1], -item))
        result.append((frame, scores[frame - 1]))
    return result


def detect(video: Path, info: dict) -> list[dict]:
    """Return hard-cut shots that exactly tile *video*.

    Frames are decoded sequentially. The returned ``end_f`` values are exclusive.
    """
    _, _, frame_count = _dimensions(info)
    cuts = _cut_frames(_read_scores(Path(video), frame_count))
    boundaries = [0, *(frame for frame, _ in cuts), frame_count]
    score_by_frame = dict(cuts)
    shots: list[dict] = []
    for index, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        adjacent_scores = [
            score_by_frame[boundary]
            for boundary in (start, end)
            if boundary in score_by_frame
        ]
        score = min(adjacent_scores) if adjacent_scores else 1.0
        confidence = 1.0 if not cuts else min(0.99, max(0.60, score / 0.12))
        shots.append(
            {
                "i": index,
                "start_f": start,
                "end_f": end,
                "conf": round(float(confidence), 3),
            }
        )
    return shots

"""Estimate camera-like motion inside detected shots."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


_ANALYSIS_WIDTH = 270


def _read_frames(video: Path, expected_frames: int) -> list[np.ndarray]:
    capture = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise ValueError(f"could not open video: {video}")
    frames: list[np.ndarray] = []
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            height, width = frame.shape[:2]
            target_width = min(width, _ANALYSIS_WIDTH)
            target_height = max(1, round(height * target_width / width))
            small = cv2.resize(
                frame, (target_width, target_height), interpolation=cv2.INTER_AREA
            )
            frames.append(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
    finally:
        capture.release()
    if len(frames) != expected_frames:
        raise ValueError(
            f"decoded frame count differs from source info: {len(frames)} != {expected_frames}"
        )
    return frames


def _feature_mask(shape: tuple[int, int]) -> np.ndarray:
    height, width = shape
    mask = np.full((height, width), 255, dtype=np.uint8)
    mask[: round(height * 0.22)] = 0
    mask[round(height * 0.55) : round(height * 0.88)] = 0
    return mask


def _transforms(frames: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    count = len(frames)
    scales = np.ones(count, dtype=np.float64)
    translations = np.zeros((count, 2), dtype=np.float64)
    qualities = np.zeros(count, dtype=np.float64)
    if count < 2:
        return scales, translations, qualities

    reference = frames[0]
    points = cv2.goodFeaturesToTrack(
        reference,
        maxCorners=500,
        qualityLevel=0.01,
        minDistance=5,
        mask=_feature_mask(reference.shape),
    )
    if points is None or len(points) < 12:
        return scales, translations, qualities
    qualities[0] = 1.0
    cv2.setRNGSeed(0)
    for index, frame in enumerate(frames[1:], start=1):
        tracked, status, _ = cv2.calcOpticalFlowPyrLK(
            reference,
            frame,
            points,
            None,
            winSize=(21, 21),
            maxLevel=3,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01),
        )
        if tracked is None or status is None:
            continue
        good = status.ravel() == 1
        if int(np.count_nonzero(good)) < 10:
            continue
        matrix, inliers = cv2.estimateAffinePartial2D(
            points[good],
            tracked[good],
            method=cv2.RANSAC,
            ransacReprojThreshold=2.0,
            maxIters=1000,
            confidence=0.99,
            refineIters=10,
        )
        if matrix is None:
            continue
        scales[index] = float(np.hypot(matrix[0, 0], matrix[0, 1]))
        translations[index] = matrix[:, 2]
        qualities[index] = (
            float(np.mean(inliers)) if inliers is not None and len(inliers) else 0.0
        )
    return scales, translations, qualities


def _smooth(values: np.ndarray) -> np.ndarray:
    if len(values) < 3:
        return values.copy()
    padded = np.pad(values, (1, 1), mode="edge")
    return np.asarray(
        [np.median(padded[index : index + 3]) for index in range(len(values))],
        dtype=np.float64,
    )


def _change_bounds(progress: np.ndarray) -> tuple[int, int]:
    above_start = np.flatnonzero(progress >= 0.05)
    above_end = np.flatnonzero(progress >= 0.95)
    if not len(above_start) or not len(above_end):
        return 0, len(progress) - 1
    start = max(0, int(above_start[0]) - 2)
    end = min(len(progress) - 1, int(above_end[0]) + 2)
    return start, max(start + 1, end)


def _scale_run(
    shot_index: int,
    shot_start: int,
    scales: np.ndarray,
    qualities: np.ndarray,
) -> dict | None:
    if len(scales) < 4 or float(np.mean(qualities > 0.0)) < 0.75:
        return None
    smooth = _smooth(scales)
    edge = min(5, len(smooth))
    # Every transform is measured against the shot's first decoded frame, whose
    # scale is exactly the 1.0 baseline even when a ramp begins immediately.
    initial = float(smooth[0])
    final = float(np.median(smooth[-edge:]))
    delta = final - initial
    if abs(delta) < 0.018:
        return None
    signed_steps = np.diff(smooth) * np.sign(delta)
    meaningful = np.abs(np.diff(smooth)) >= 0.0005
    if np.any(meaningful) and float(np.mean(signed_steps[meaningful] >= -0.0005)) < 0.75:
        return None
    progress = np.clip((smooth - initial) / delta, 0.0, 1.0)
    start, end = _change_bounds(progress)
    duration = end - start
    if delta < 0:
        kind = "pull_out"
    else:
        kind = "punch_in" if duration <= 15 else "slow_push"
    confidence = min(0.99, max(0.50, float(np.median(qualities[qualities > 0.0]))))
    return {
        "shot": shot_index,
        "kind": kind,
        "scale_from": round(initial, 2),
        "scale_to": round(final, 2),
        "start_f": shot_start + start,
        "end_f": shot_start + end,
        "conf": round(confidence, 3),
    }


def _pan_run(
    shot_index: int,
    shot_start: int,
    scales: np.ndarray,
    translations: np.ndarray,
    qualities: np.ndarray,
    width: int,
    height: int,
) -> dict | None:
    if len(scales) < 4 or float(np.ptp(_smooth(scales))) > 0.01:
        return None
    edge = min(5, len(translations))
    final = np.median(translations[-edge:], axis=0)
    distance = float(np.hypot(final[0] / width, final[1] / height))
    if distance <= 0.03:
        return None
    distances = np.hypot(translations[:, 0] / width, translations[:, 1] / height)
    progress = np.clip(distances / max(distance, 1e-9), 0.0, 1.0)
    start, end = _change_bounds(progress)
    confidence = min(0.99, max(0.50, float(np.median(qualities[qualities > 0.0]))))
    return {
        "shot": shot_index,
        "kind": "pan",
        "scale_from": 1.0,
        "scale_to": 1.0,
        "start_f": shot_start + start,
        "end_f": shot_start + end,
        "conf": round(confidence, 3),
    }


def detect(video: Path, shots: list[dict], info: dict) -> list[dict]:
    """Return scale and translation runs measured inside *shots*."""
    try:
        expected_frames = int(info["frames"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("source info needs an integer frames value") from exc
    if expected_frames <= 0:
        raise ValueError("source frames must be positive")
    frames = _read_frames(Path(video), expected_frames)
    result: list[dict] = []
    for fallback_index, shot in enumerate(shots):
        try:
            shot_index = int(shot.get("i", fallback_index))
            start = int(shot["start_f"])
            end = int(shot["end_f"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("each shot needs integer i, start_f and end_f") from exc
        if start < 0 or end > expected_frames or end <= start:
            raise ValueError("shot frames must form a non-empty range inside the video")
        shot_frames = frames[start:end]
        scales, translations, qualities = _transforms(shot_frames)
        scale_run = _scale_run(shot_index, start, scales, qualities)
        if scale_run is not None:
            result.append(scale_run)
            continue
        height, width = shot_frames[0].shape
        pan_run = _pan_run(
            shot_index,
            start,
            scales,
            translations,
            qualities,
            width,
            height,
        )
        if pan_run is not None:
            result.append(pan_run)
    return result

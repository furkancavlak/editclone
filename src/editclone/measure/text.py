"""Detect temporally stable, stroke-like on-screen text without OCR."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np


_ANALYSIS_WIDTH = 540


@dataclass
class _Candidate:
    box: tuple[int, int, int, int]
    signature: np.ndarray
    density: float


@dataclass
class _Track:
    start: int
    end: int
    boxes: list[tuple[int, int, int, int]] = field(default_factory=list)
    signature: np.ndarray | None = None
    densities: list[float] = field(default_factory=list)


def _iou(first: tuple[int, int, int, int], second: tuple[int, int, int, int]) -> float:
    ax0, ay0, ax1, ay1 = first
    bx0, by0, bx1, by1 = second
    intersection = max(0, min(ax1, bx1) - max(ax0, bx0)) * max(
        0, min(ay1, by1) - max(ay0, by0)
    )
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - intersection
    return intersection / union if union else 0.0


def _signature(mask: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    x0, y0, x1, y1 = box
    crop = mask[y0:y1, x0:x1]
    return cv2.resize(crop, (64, 16), interpolation=cv2.INTER_AREA) >= 96


def _signature_similarity(first: np.ndarray, second: np.ndarray) -> float:
    return float(np.mean(first == second))


def _line_candidates(frame: np.ndarray) -> list[_Candidate]:
    height, width = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    saturation = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[:, :, 1]
    local = cv2.GaussianBlur(gray, (0, 0), 4.0)
    ink = ((gray >= 178) & ((saturation <= 110) | (gray.astype(np.int16) - local >= 42)))
    mask = ink.astype(np.uint8) * 255
    kernel_width = max(5, round(width / 60)) | 1
    joined = cv2.morphologyEx(
        mask,
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_width, 3)),
    )
    count, _, stats, _ = cv2.connectedComponentsWithStats(joined)
    parts: list[tuple[int, int, int, int, int]] = []
    min_height = max(5, round(height * 0.008))
    max_height = max(min_height + 1, round(height * 0.08))
    for index in range(1, count):
        x, y, part_width, part_height, area = (int(value) for value in stats[index])
        if min_height <= part_height <= max_height and area >= min_height * 2:
            parts.append((x, y, x + part_width, y + part_height, area))

    groups: list[list[tuple[int, int, int, int, int]]] = []
    for part in sorted(parts, key=lambda item: (item[1] + item[3], item[0])):
        center_y = (part[1] + part[3]) / 2.0
        match: list[tuple[int, int, int, int, int]] | None = None
        for group in groups:
            group_y = float(np.median([(item[1] + item[3]) / 2.0 for item in group]))
            group_height = float(np.median([item[3] - item[1] for item in group]))
            if abs(center_y - group_y) <= max(3.0, group_height * 0.45):
                nearest_gap = min(
                    max(0, max(item[0], part[0]) - min(item[2], part[2])) for item in group
                )
                if nearest_gap <= max(width * 0.055, group_height * 2.5):
                    match = group
                    break
        if match is None:
            groups.append([part])
        else:
            match.append(part)

    candidates: list[_Candidate] = []
    for group in groups:
        x0 = max(0, min(item[0] for item in group) - 1)
        y0 = max(0, min(item[1] for item in group) - 1)
        x1 = min(width, max(item[2] for item in group) + 1)
        y1 = min(height, max(item[3] for item in group) + 1)
        box_width = x1 - x0
        box_height = y1 - y0
        if box_width < width * 0.07 or box_height <= 0 or box_width / box_height < 1.8:
            continue
        density = float(np.mean(mask[y0:y1, x0:x1] > 0))
        if not 0.06 <= density <= 0.78:
            continue
        candidates.append(_Candidate((x0, y0, x1, y1), _signature(mask, (x0, y0, x1, y1)), density))
    return sorted(candidates, key=lambda item: (item.box[1], item.box[0]))


def _matches(track: _Track, candidate: _Candidate) -> bool:
    if track.signature is None:
        return False
    last = track.boxes[-1]
    last_center_y = (last[1] + last[3]) / 2.0
    center_y = (candidate.box[1] + candidate.box[3]) / 2.0
    height = max(last[3] - last[1], candidate.box[3] - candidate.box[1])
    return (
        abs(last_center_y - center_y) <= max(3.0, height * 0.35)
        and _iou(last, candidate.box) >= 0.55
        and _signature_similarity(track.signature, candidate.signature) >= 0.84
    )


def _track_candidates(frames: list[np.ndarray]) -> list[_Track]:
    active: list[_Track] = []
    finished: list[_Track] = []
    for frame_index, frame in enumerate(frames):
        candidates = _line_candidates(frame)
        used: set[int] = set()
        next_active: list[_Track] = []
        for track in active:
            options = [
                (index, candidate)
                for index, candidate in enumerate(candidates)
                if index not in used and _matches(track, candidate)
            ]
            if not options:
                finished.append(track)
                continue
            candidate_index, candidate = max(
                options,
                key=lambda item: (
                    _signature_similarity(track.signature, item[1].signature),
                    _iou(track.boxes[-1], item[1].box),
                    -item[0],
                ),
            )
            used.add(candidate_index)
            track.end = frame_index + 1
            track.boxes.append(candidate.box)
            track.signature = candidate.signature
            track.densities.append(candidate.density)
            next_active.append(track)
        for candidate_index, candidate in enumerate(candidates):
            if candidate_index in used:
                continue
            next_active.append(
                _Track(
                    start=frame_index,
                    end=frame_index + 1,
                    boxes=[candidate.box],
                    signature=candidate.signature,
                    densities=[candidate.density],
                )
            )
        active = next_active
    finished.extend(active)
    return finished


def _median_box(boxes: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int]:
    values = np.asarray(boxes, dtype=np.float64)
    return tuple(int(round(value)) for value in np.median(values, axis=0))  # type: ignore[return-value]


def _is_cut_boundary(frame: int, cuts: set[int]) -> bool:
    return any(abs(frame - cut) <= 1 for cut in cuts)


def _accepted_tracks(
    tracks: list[_Track], shots: list[dict], frame_count: int, width: int, height: int
) -> list[_Track]:
    cuts = {0, frame_count}
    for shot in shots:
        cuts.add(int(shot["start_f"]))
        cuts.add(int(shot["end_f"]))
    basic = [
        track
        for track in tracks
        if track.end - track.start >= 3
        and not (_is_cut_boundary(track.start, cuts) and _is_cut_boundary(track.end, cuts))
    ]
    lower = [track for track in basic if (_median_box(track.boxes)[1] + _median_box(track.boxes)[3]) / 2 >= height * 0.5]
    caption_like: set[int] = set()
    for index, track in enumerate(lower):
        box = _median_box(track.boxes)
        center_y = (box[1] + box[3]) / 2.0
        peers = 0
        for other in lower:
            other_box = _median_box(other.boxes)
            other_y = (other_box[1] + other_box[3]) / 2.0
            if abs(center_y - other_y) <= height * 0.035:
                peers += 1
        if peers >= 2:
            caption_like.add(id(track))
    accepted: list[_Track] = []
    for track in basic:
        box = _median_box(track.boxes)
        center_y = (box[1] + box[3]) / 2.0
        if center_y >= height * 0.5:
            if id(track) in caption_like:
                accepted.append(track)
            continue
        box_width = box[2] - box[0]
        box_motion = float(np.max(np.ptp(np.asarray(track.boxes), axis=0)))
        # A title is a substantial, stable line. Short fragments created while a
        # textured picture zooms are deliberately not called text.
        if (
            track.end - track.start >= 12
            and box_width >= width * 0.18
            and center_y >= height * 0.05
            and box_motion <= 2.0
        ):
            accepted.append(track)
    return accepted


def detect(video: Path, shots: list[dict], info: dict) -> list[dict]:
    """Return temporally tracked text boxes without recognizing their content."""
    try:
        expected_frames = int(info["frames"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("source info needs an integer frames value") from exc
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
            frames.append(
                cv2.resize(frame, (target_width, target_height), interpolation=cv2.INTER_AREA)
            )
    finally:
        capture.release()
    if len(frames) != expected_frames:
        raise ValueError(
            f"decoded frame count differs from source info: {len(frames)} != {expected_frames}"
        )
    if not frames:
        return []
    height, width = frames[0].shape[:2]
    tracks = _accepted_tracks(
        _track_candidates(frames), shots, expected_frames, width, height
    )
    result: list[dict] = []
    for track in sorted(tracks, key=lambda item: (item.start, item.end, _median_box(item.boxes))):
        x0, y0, x1, y1 = _median_box(track.boxes)
        center_y = (y0 + y1) / 2.0
        kind = "caption" if center_y >= height * 0.5 else "title"
        coordinate_jitter = float(
            np.max(np.std(np.asarray(track.boxes, dtype=np.float64), axis=0))
        )
        stability = 1.0 - min(1.0, coordinate_jitter / 8.0)
        density_score = min(1.0, float(np.median(track.densities)) / 0.20)
        confidence = max(0.45, min(0.98, 0.55 + 0.25 * stability + 0.18 * density_score))
        result.append(
            {
                "start_f": track.start,
                "end_f": track.end,
                "box_norm": [
                    round(x0 / width, 6),
                    round(y0 / height, 6),
                    round((x1 - x0) / width, 6),
                    round((y1 - y0) / height, 6),
                ],
                "kind": kind,
                "conf": round(confidence, 3),
            }
        )
    return result


def caption_groups(
    text_runs: list[dict], words: list[dict] | None, info: dict
) -> list[dict]:
    """Return one word-count entry for every detected caption run."""
    try:
        fps = float(info["fps"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("source info needs a numeric fps value") from exc
    if fps <= 0:
        raise ValueError("source fps must be positive")
    result: list[dict] = []
    for run in text_runs:
        if run.get("kind") != "caption":
            continue
        start_f = int(run["start_f"])
        end_f = int(run["end_f"])
        confidence = float(run.get("conf", 0.0))
        if words is not None:
            n_words = 0
            for word in words:
                try:
                    midpoint_f = ((float(word["start_s"]) + float(word["end_s"])) / 2.0) * fps
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError("each word needs numeric start_s and end_s") from exc
                if start_f <= midpoint_f < end_f:
                    n_words += 1
            group_conf = confidence
        else:
            box_width = float(run.get("box_norm", [0.0, 0.0, 0.0, 0.0])[2])
            n_words = max(1, int(round(box_width * 9.0)))
            group_conf = confidence * 0.55
        result.append(
            {
                "start_f": start_f,
                "end_f": end_f,
                "n_words": n_words,
                "conf": round(max(0.0, min(1.0, group_conf)), 3),
            }
        )
    return result

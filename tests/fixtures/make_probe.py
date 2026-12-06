"""Build the deterministic watcher probe and its exact frame oracle.

``probe.truth.json`` intentionally has no product schema.  Its fields are:
``size`` (``[width, height]``), ``fps``, ``frames``, ``events`` and ``still``.
Each event has ``id``, one observation ``kind`` from contract section 18,
exclusive ``start_f``/``end_f``, either ``magnitude_px`` or a ``magnitude``
object with a unit, a plain description, free ``from``/``to`` states,
``motion`` and a normalized local box (or ``null`` for whole-frame events).
Pixel magnitudes are stated at 1080 px width and scale with output width.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np


_SRC = Path(__file__).resolve().parents[2] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from editclone import proc  # noqa: E402


REFERENCE_WIDTH = 1080
DEFAULT_FPS = 30
TEXT_BOX = [0.08, 0.58, 0.84, 0.24]
BAR_BOX = [0.08, 0.035, 0.84, 0.04]
ARROW_BOX = [0.67, 0.30, 0.25, 0.22]
STICKER_BOX = [0.64, 0.16, 0.27, 0.22]
KINDS = {
    "cut", "zoom", "pan", "shake", "speed", "text_in", "text_out",
    "caption_style", "transition", "layer", "graphic", "color", "effect", "other",
}
MOTIONS = {
    "instant", "linear", "ease_in", "ease_out", "ease_in_out", "spring",
    "overshoot", "unknown",
}


@dataclass(frozen=True)
class _Event:
    id: str
    tag: str
    kind: str
    start_f: int
    end_f: int
    magnitude_px: float | None
    magnitude: dict[str, Any] | None
    what: str
    before: dict[str, Any]
    after: dict[str, Any]
    motion: str
    box_norm: list[float] | None
    data: dict[str, Any]

    def truth(self) -> dict[str, Any]:
        item: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "start_f": self.start_f,
            "end_f": self.end_f,
        }
        if self.magnitude_px is not None:
            item["magnitude_px"] = self.magnitude_px
        else:
            item["magnitude"] = self.magnitude
        item.update(
            {
                "what": self.what,
                "from": self.before,
                "to": self.after,
                "motion": self.motion,
                "box_norm": self.box_norm,
            }
        )
        return item


def _definitions() -> list[tuple[str, float | str | None, int]]:
    """Mixed-order event recipe: (tag, magnitude/target, active frames)."""
    return [
        ("zoom_jump", 4, 1), ("text_color", "#F0F0F0", 1), ("pan_x", 4, 1),
        ("zoom_ramp", 1, 6), ("text_move_y", 4, 1), ("arrow_one", None, 1),
        ("zoom_jump", 1, 1), ("pan_y", 8, 1), ("text_shadow", 2, 1),
        ("hard_cut", None, 1), ("zoom_ramp", 8, 6), ("text_grow", 5, 1),
        ("pan_x", 1, 1), ("zoom_jump", 16, 1), ("progress", 2, 60),
        ("highlight", None, 24), ("zoom_ramp", 2, 6), ("pan_y", 2, 1),
        ("crossfade", None, 4), ("zoom_jump", 8, 1),
        ("text_color", "#FFE14A", 1), ("pan_x", 8, 1),
        ("zoom_ramp", 16, 6), ("flash", 30, 2), ("text_move_x", 1, 1),
        ("zoom_jump", 2, 1), ("text_shadow", 8, 1), ("single_picture", None, 1),
        ("hard_cut", None, 1), ("zoom_ramp", 4, 6), ("pan_y", 1, 1),
        ("text_move_y", 8, 1), ("text_grow", 2, 1), ("sticker", None, 8),
        ("pan_x", 2, 1), ("text_shadow", 4, 1), ("arrow_two", None, 2),
        ("text_grow", 10, 1), ("text_move_x", 2, 1), ("pan_y", 4, 1),
        ("hard_cut", None, 1),
    ]


@lru_cache(maxsize=1)
def _events() -> tuple[_Event, ...]:
    cursor = 45
    scene = 0
    scale_px = 0.0
    shift_x = 0.0
    shift_y = 0.0
    text_x = 0.0
    text_y = 0.0
    text_color = "#FFFFFF"
    text_shadow = 0.0
    text_growth = 0.0
    result: list[_Event] = []
    long_gaps_after = {3, 12, 21, 30}

    for index, (tag, value, duration) in enumerate(_definitions(), start=1):
        start = cursor
        end = start + duration
        kind = "other"
        magnitude_px: float | None = None
        magnitude: dict[str, Any] | None = None
        motion = "instant"
        box: list[float] | None = None
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        data: dict[str, Any] = {}
        what = tag.replace("_", " ").capitalize()

        if tag.startswith("zoom_"):
            amount = float(value)
            kind = "zoom"
            magnitude_px = amount
            before = {"scale": round(1.0 + scale_px / REFERENCE_WIDTH, 9)}
            scale_px += amount
            after = {"scale": round(1.0 + scale_px / REFERENCE_WIDTH, 9)}
            motion = "ease_out" if tag == "zoom_ramp" else "instant"
            what = f"Whole-picture scale widens by {amount:g} px at 1080 px width."
            data = {"amount": amount}
        elif tag in {"pan_x", "pan_y"}:
            amount = float(value)
            kind = "pan"
            magnitude_px = amount
            axis = "x" if tag.endswith("x") else "y"
            before = {"x_px": shift_x, "y_px": shift_y}
            if axis == "x":
                shift_x += amount
            else:
                shift_y += amount
            after = {"x_px": shift_x, "y_px": shift_y}
            what = f"Whole picture shifts {amount:g} px on the {axis}-axis at 1080 px width."
            data = {"amount": amount, "axis": axis}
        elif tag.startswith("text_move_"):
            amount = float(value)
            axis = "x" if tag.endswith("x") else "y"
            kind = "caption_style"
            magnitude_px = amount
            box = TEXT_BOX
            before = {"x_px": text_x, "y_px": text_y}
            if axis == "x":
                text_x += amount
            else:
                text_y += amount
            after = {"x_px": text_x, "y_px": text_y}
            what = f"Text move by {amount:g} px on the {axis}-axis at 1080 px width."
            data = {"amount": amount, "axis": axis}
        elif tag == "text_color":
            kind = "caption_style"
            magnitude = {"value": value, "unit": "hex_color"}
            box = TEXT_BOX
            before = {"color": text_color}
            text_color = str(value)
            after = {"color": text_color}
            what = f"Text color changes from {before['color']} to {text_color}."
            data = {"color": text_color}
        elif tag == "text_shadow":
            amount = float(value)
            kind = "caption_style"
            magnitude_px = amount
            box = TEXT_BOX
            before = {"shadow_offset_px": text_shadow}
            text_shadow = amount
            after = {"shadow_offset_px": text_shadow}
            what = f"Text shadow offset becomes {amount:g} px at 1080 px width."
            data = {"offset": amount}
        elif tag == "text_grow":
            amount = float(value)
            kind = "caption_style"
            magnitude = {"value": amount, "unit": "percent"}
            box = TEXT_BOX
            before = {"growth_percent": text_growth}
            text_growth = amount
            after = {"growth_percent": text_growth}
            what = f"Text grows to {amount:g} percent above its base size."
            data = {"growth": amount}
        elif tag == "highlight":
            kind = "caption_style"
            magnitude = {"value": 8, "unit": "frames_per_word"}
            box = TEXT_BOX
            before = {"highlighted_word": None}
            after = {"highlighted_word": 2}
            motion = "linear"
            what = "Three words take the highlight color in turn for 8 frames each."
        elif tag == "hard_cut":
            kind = "cut"
            magnitude = {"value": 1, "unit": "cut"}
            before = {"picture": scene}
            scene += 1
            after = {"picture": scene}
            what = "Hard cut to a different fixed picture."
            data = {"from_scene": scene - 1, "to_scene": scene}
            scale_px = shift_x = shift_y = 0.0
        elif tag == "crossfade":
            kind = "transition"
            magnitude = {"value": duration, "unit": "frames"}
            before = {"picture": scene, "opacity": 1.0}
            scene += 1
            after = {"picture": scene, "opacity": 1.0}
            motion = "linear"
            what = "Four-frame crossfade to a different fixed picture."
            data = {"from_scene": scene - 1, "to_scene": scene}
            scale_px = shift_x = shift_y = 0.0
        elif tag == "flash":
            kind = "color"
            magnitude = {"value": 30, "unit": "percent_opacity"}
            before = {"white_opacity": 0.0}
            after = {"white_opacity": 0.0}
            what = "White flash at 30 percent opacity for exactly two frames."
        elif tag == "single_picture":
            kind = "cut"
            magnitude = {"value": 1, "unit": "frames"}
            before = {"picture": scene}
            after = {"picture": scene}
            what = "A different picture appears for exactly one frame."
            data = {"temporary_scene": scene + 5}
        elif tag in {"arrow_one", "arrow_two"}:
            kind = "graphic"
            magnitude = {"value": duration, "unit": "frames"}
            box = ARROW_BOX
            before = {"arrow": False}
            after = {"arrow": False}
            what = f"A small arrow is visible for exactly {duration} frame{'s' if duration > 1 else ''}."
        elif tag == "progress":
            kind = "graphic"
            magnitude_px = 2.0
            box = BAR_BOX
            before = {"width_px": 0}
            after = {"width_px": 120}
            motion = "linear"
            what = "Top progress bar grows by 2 px per frame for 60 frames at 1080 px width."
        elif tag == "sticker":
            kind = "graphic"
            magnitude = {"value": duration, "unit": "frames"}
            box = STICKER_BOX
            before = {"sticker_scale": 0.0}
            after = {"sticker_scale": 1.0}
            motion = "overshoot"
            what = "Emoji-like sticker pops in with overshoot over eight frames."
        else:  # pragma: no cover - recipe and renderer are deliberately exhaustive
            raise AssertionError(tag)

        result.append(
            _Event(
                id=f"probe_{index:02d}", tag=tag, kind=kind,
                start_f=start, end_f=end, magnitude_px=magnitude_px,
                magnitude=magnitude, what=what, before=before, after=after,
                motion=motion, box_norm=box, data=data,
            )
        )
        gap = 48 if index in long_gaps_after else 30
        cursor = end + gap
    return tuple(result)


def _frame_count() -> int:
    return _events()[-1].end_f + 45


def _still_ranges() -> list[list[int]]:
    events = _events()
    ranges = [[0, events[0].start_f]]
    ranges.extend(
        [left.end_f, right.start_f]
        for left, right in zip(events, events[1:])
        if right.start_f - left.end_f >= 45
    )
    ranges.append([events[-1].end_f, _frame_count()])
    return ranges


@lru_cache(maxsize=24)
def _background(size: tuple[int, int], scene: int) -> np.ndarray:
    width, height = size
    rng = np.random.default_rng(820_000 + scene)
    y, x = np.mgrid[0:height, 0:width]
    base = float(72 + (scene * 19) % 64)
    luminance = base + 30.0 * x / max(width - 1, 1) + 20.0 * y / max(height - 1, 1)
    luminance += 5.0 * np.sin(x / max(width / 26.0, 1.0) + scene)
    fine = ((x * 13 + y * 7 + scene * 17) % 11 - 5) * 0.65
    image = np.empty((height, width, 3), dtype=np.float32)
    tint = np.array([scene % 3 * 3 - 3, (scene + 1) % 3 * 2 - 2, 2], dtype=np.float32)
    image[:] = luminance[..., None] + fine[..., None] + tint
    image = np.clip(image, 0, 255).astype(np.uint8)

    for _ in range(34):
        cx = int(rng.integers(0, width))
        cy = int(rng.integers(0, height))
        axes = (
            int(rng.integers(max(4, width // 45), max(5, width // 8))),
            int(rng.integers(max(4, height // 70), max(5, height // 12))),
        )
        gray = int(rng.integers(55, 205))
        delta = int(rng.integers(-5, 6))
        color = (gray - delta, gray, gray + delta)
        cv2.ellipse(image, (cx, cy), axes, float(rng.integers(0, 180)), 0, 360, color, -1, cv2.LINE_AA)

    # A fixed head-and-shoulders silhouette makes the picture resemble talking footage.
    center = (int(width * (0.46 + 0.035 * ((scene % 3) - 1))), int(height * 0.39))
    dark = (38 + scene % 4 * 3,) * 3
    cv2.circle(image, center, max(8, int(width * 0.105)), dark, -1, cv2.LINE_AA)
    cv2.ellipse(
        image, (center[0], int(height * 0.66)),
        (max(12, int(width * 0.25)), max(18, int(height * 0.22))),
        0, 180, 360, dark, -1, cv2.LINE_AA,
    )
    image.flags.writeable = False
    return image


def _hex_bgr(value: str) -> tuple[int, int, int]:
    value = value.removeprefix("#")
    red, green, blue = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    return blue, green, red


def _state_at(n: int) -> dict[str, Any]:
    state: dict[str, Any] = {
        "scene": 0, "scale_px": 0.0, "shift_x": 0.0, "shift_y": 0.0,
        "text_x": 0.0, "text_y": 0.0, "text_color": "#FFFFFF",
        "text_shadow": 0.0, "text_growth": 0.0, "highlight": None,
        "progress": None, "sticker": None, "crossfade": None,
        "flash": False, "temporary_scene": None, "arrow": False,
    }
    for event in _events():
        if n < event.start_f:
            break
        active = n < event.end_f
        if event.tag == "hard_cut":
            state["scene"] = event.data["to_scene"]
            state["scale_px"] = state["shift_x"] = state["shift_y"] = 0.0
        elif event.tag == "crossfade":
            if active:
                step = n - event.start_f + 1
                state["crossfade"] = (
                    event.data["from_scene"], event.data["to_scene"], step / (event.end_f - event.start_f)
                )
            else:
                state["scene"] = event.data["to_scene"]
                state["crossfade"] = None
                state["scale_px"] = state["shift_x"] = state["shift_y"] = 0.0
        elif event.tag.startswith("zoom_"):
            amount = event.data["amount"]
            if event.tag == "zoom_jump" or not active:
                state["scale_px"] += amount
            else:
                t = (n - event.start_f + 1) / (event.end_f - event.start_f)
                state["scale_px"] += amount * (1.0 - (1.0 - t) ** 3)
        elif event.tag in {"pan_x", "pan_y"}:
            key = "shift_x" if event.data["axis"] == "x" else "shift_y"
            state[key] += event.data["amount"]
        elif event.tag.startswith("text_move_"):
            key = "text_x" if event.data["axis"] == "x" else "text_y"
            state[key] += event.data["amount"]
        elif event.tag == "text_color":
            state["text_color"] = event.data["color"]
        elif event.tag == "text_shadow":
            state["text_shadow"] = event.data["offset"]
        elif event.tag == "text_grow":
            state["text_growth"] = event.data["growth"]
        elif event.tag == "highlight":
            state["highlight"] = min((n - event.start_f) // 8, 2) if active else 2
        elif event.tag == "progress":
            state["progress"] = min(n - event.start_f + 1, 60)
        elif event.tag == "sticker":
            state["sticker"] = min(n - event.start_f, 7) if active else 7
        elif event.tag == "flash":
            state["flash"] = active
        elif event.tag == "single_picture":
            state["temporary_scene"] = event.data["temporary_scene"] if active else None
        elif event.tag in {"arrow_one", "arrow_two"}:
            state["arrow"] = active
    return state


def _draw_text(image: np.ndarray, state: dict[str, Any], size: tuple[int, int]) -> None:
    width, height = size
    ratio = width / REFERENCE_WIDTH
    font = cv2.FONT_HERSHEY_DUPLEX
    scale = max(0.35, width / 540.0 * 0.78)
    thickness = max(1, int(round(width / 540.0 * 2)))
    words = ("SEE", "EVERY", "CHANGE")
    gap = max(4, int(round(13 * width / 540.0)))
    sizes = [cv2.getTextSize(word, font, scale, thickness)[0] for word in words]
    total_w = sum(item[0] for item in sizes) + gap * 2
    x = int(round(width * 0.5 - total_w * 0.5))
    baseline_y = int(round(height * 0.72))
    shadow = int(round(state["text_shadow"] * ratio))
    ink = np.zeros_like(image)
    alpha = np.zeros((height, width), dtype=np.uint8)
    for word_i, (word, (word_w, _)) in enumerate(zip(words, sizes, strict=True)):
        if shadow:
            cv2.putText(
                ink, word, (x + shadow, baseline_y + shadow), font, scale,
                (18, 18, 18), thickness + 1, cv2.LINE_AA,
            )
            cv2.putText(
                alpha, word, (x + shadow, baseline_y + shadow), font, scale,
                255, thickness + 1, cv2.LINE_AA,
            )
        color = "#FFE14A" if state["highlight"] == word_i else state["text_color"]
        cv2.putText(ink, word, (x, baseline_y), font, scale, _hex_bgr(color), thickness, cv2.LINE_AA)
        cv2.putText(alpha, word, (x, baseline_y), font, scale, 255, thickness, cv2.LINE_AA)
        x += word_w + gap
    text_dx = float(state["text_x"] * ratio)
    text_dy = float(state["text_y"] * ratio)
    text_scale = 1.0 + float(state["text_growth"]) / 100.0
    if text_dx or text_dy or text_scale != 1.0:
        matrix = cv2.getRotationMatrix2D((width * 0.5, height * 0.69), 0.0, text_scale)
        matrix[:, 2] += (text_dx, text_dy)
        ink = cv2.warpAffine(ink, matrix, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        alpha = cv2.warpAffine(alpha, matrix, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    coverage = alpha.astype(np.float32)[..., None] / 255.0
    image[:] = np.clip(ink.astype(np.float32) + image.astype(np.float32) * (1.0 - coverage), 0, 255).astype(np.uint8)


def _draw_progress(image: np.ndarray, step: int, width: int, height: int) -> None:
    ratio = width / REFERENCE_WIDTH
    x0 = int(round(width * BAR_BOX[0]))
    y0 = int(round(height * BAR_BOX[1]))
    bar_w = max(1, int(round(step * 2 * ratio)))
    bar_h = max(3, int(round(height * 0.018)))
    cv2.rectangle(image, (x0, y0), (min(width - 1, x0 + bar_w - 1), y0 + bar_h), (74, 225, 255), -1)


def _draw_arrow(image: np.ndarray, width: int, height: int) -> None:
    start = (int(width * 0.72), int(height * 0.46))
    end = (int(width * 0.84), int(height * 0.35))
    cv2.arrowedLine(image, start, end, (40, 220, 255), max(2, width // 180), cv2.LINE_AA, tipLength=0.32)


def _draw_sticker(image: np.ndarray, step: int, width: int, height: int) -> None:
    scales = (0.35, 0.70, 1.05, 1.18, 1.10, 1.03, 0.99, 1.0)
    scale = scales[step]
    center = (int(width * 0.775), int(height * 0.27))
    radius = max(2, int(round(width * 0.085 * scale)))
    cv2.circle(image, center, radius, (55, 215, 245), -1, cv2.LINE_AA)
    eye_r = max(1, radius // 10)
    for side in (-1, 1):
        cv2.circle(image, (center[0] + side * radius // 3, center[1] - radius // 5), eye_r, (25, 25, 25), -1, cv2.LINE_AA)
    cv2.ellipse(image, center, (radius // 2, radius // 2), 0, 20, 160, (25, 25, 25), max(1, radius // 12), cv2.LINE_AA)


def frame(n: int, size: tuple[int, int] = (1080, 1920)) -> np.ndarray:
    """Return exact BGR oracle pixels for zero-based frame *n*."""
    width, height = (int(size[0]), int(size[1]))
    if width < 64 or height < 64:
        raise ValueError("probe size must be at least 64x64")
    if n < 0 or n >= _frame_count():
        raise ValueError(f"frame out of range: {n}")
    state = _state_at(n)
    if state["crossfade"] is not None:
        from_scene, to_scene, alpha = state["crossfade"]
        image = cv2.addWeighted(
            _background((width, height), from_scene), 1.0 - alpha,
            _background((width, height), to_scene), alpha, 0.0,
        )
    else:
        scene = state["temporary_scene"] if state["temporary_scene"] is not None else state["scene"]
        image = _background((width, height), scene).copy()

    _draw_text(image, state, (width, height))
    ratio = width / REFERENCE_WIDTH
    scale = 1.0 + state["scale_px"] / REFERENCE_WIDTH
    dx = state["shift_x"] * ratio
    dy = state["shift_y"] * ratio
    if abs(scale - 1.0) > 1e-12 or dx or dy:
        center = ((width - 1) / 2.0, (height - 1) / 2.0)
        matrix = cv2.getRotationMatrix2D(center, 0.0, scale)
        matrix[:, 2] += (dx, dy)
        image = cv2.warpAffine(
            image, matrix, (width, height), flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REFLECT_101,
        )

    if state["progress"] is not None:
        _draw_progress(image, state["progress"], width, height)
    if state["sticker"] is not None:
        _draw_sticker(image, state["sticker"], width, height)
    if state["arrow"]:
        _draw_arrow(image, width, height)
    if state["flash"]:
        white = np.full_like(image, 255)
        image = cv2.addWeighted(image, 0.70, white, 0.30, 0.0)
    return np.ascontiguousarray(image)


def _truth(size: tuple[int, int], fps: int) -> dict[str, Any]:
    return {
        "size": [int(size[0]), int(size[1])],
        "fps": int(fps),
        "frames": _frame_count(),
        "events": [event.truth() for event in _events()],
        "still": _still_ranges(),
    }


def _check_truth(document: dict[str, Any]) -> None:
    if list(document) != ["size", "fps", "frames", "events", "still"]:
        raise ValueError("invalid probe truth top-level fields")
    width, height = document["size"]
    if not all(isinstance(item, int) and item > 0 for item in (width, height, document["fps"], document["frames"])):
        raise ValueError("invalid probe truth dimensions")
    required = {"id", "kind", "start_f", "end_f", "what", "from", "to", "motion", "box_norm"}
    previous: dict[str, Any] | None = None
    ids: set[str] = set()
    for event in document["events"]:
        if not required.issubset(event) or (("magnitude_px" in event) == ("magnitude" in event)):
            raise ValueError(f"invalid probe event fields: {event.get('id')}")
        if event["id"] in ids or event["kind"] not in KINDS or event["motion"] not in MOTIONS:
            raise ValueError(f"invalid probe event identity: {event.get('id')}")
        ids.add(event["id"])
        if not (0 < event["start_f"] < event["end_f"] <= document["frames"]):
            raise ValueError(f"invalid probe event range: {event['id']}")
        if previous is not None and event["start_f"] - previous["end_f"] < 30:
            raise ValueError(f"probe events are too close: {previous['id']}, {event['id']}")
        previous = event
        box = event["box_norm"]
        if box is not None and (len(box) != 4 or any(not 0.0 <= float(item) <= 1.0 for item in box)):
            raise ValueError(f"invalid probe event box: {event['id']}")
    if len(document["still"]) < 4 or any(end - start < 45 for start, end in document["still"]):
        raise ValueError("probe truth needs four still stretches of at least 45 frames")


def _render(path: Path, size: tuple[int, int], fps: int) -> None:
    width, height = size
    command = [
        proc.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s:v", f"{width}x{height}",
        "-r", str(fps), "-i", "pipe:0",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
        "-map", "0:v:0", "-map", "1:a:0", "-frames:v", str(_frame_count()),
        "-c:v", "libx264", "-preset", "medium", "-crf", "12", "-g", str(fps),
        "-keyint_min", str(fps), "-sc_threshold", "0", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k", "-shortest", path,
    ]
    process = proc.popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdin is not None and process.stderr is not None
    try:
        for frame_i in range(_frame_count()):
            process.stdin.write(memoryview(frame(frame_i, size)).cast("B"))
        process.stdin.close()
        stderr = process.stderr.read().decode("utf-8", "replace")
        returncode = process.wait(timeout=600)
    except (BrokenPipeError, OSError) as error:
        try:
            process.stdin.close()
        except OSError:
            pass
        stderr = process.stderr.read().decode("utf-8", "replace")
        process.wait()
        raise proc.ProcError(command, process.returncode, " | ".join(stderr.strip().splitlines()[-6:])) from error
    if returncode:
        raise proc.ProcError(command, returncode, " | ".join(stderr.strip().splitlines()[-6:]))


def build(
    out_dir: Path,
    size: tuple[int, int] = (1080, 1920),
    fps: int = DEFAULT_FPS,
) -> Path:
    """Write ``probe.mp4`` and ``probe.truth.json``; return the video path."""
    out_dir = Path(out_dir)
    size = (int(size[0]), int(size[1]))
    if fps <= 0:
        raise ValueError("fps must be positive")
    document = _truth(size, fps)
    _check_truth(document)
    out_dir.mkdir(parents=True, exist_ok=True)
    truth_path = out_dir / "probe.truth.json"
    truth_path.write_bytes((json.dumps(document, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    video_path = out_dir / "probe.mp4"
    _render(video_path, size, fps)
    return video_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the deterministic EditClone watcher probe.")
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--size", default="1080x1920")
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS)
    args = parser.parse_args()
    try:
        width, height = (int(item) for item in args.size.lower().split("x", 1))
        result = build(args.out_dir, (width, height), args.fps)
    except (ValueError, OSError, proc.ProcError, proc.ToolMissing) as error:
        parser.error(str(error))
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

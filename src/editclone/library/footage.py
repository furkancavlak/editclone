"""Cheap measurement of a raw recording against an editor's footage_requirements (docs/contracts.md section 24).

Measured: mean luma (0..255) and whether the camera moves (background border changes between frames). Headroom needs a
face or person box and is NOT measured here; a requirement for it is reported as unchecked so the planner looks.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from editclone import proc
from editclone.apply.reader import recording_info

W, H, SAMPLE_FPS, MAX_S = 64, 36, 2, 30
STILL_BELOW, MOVING_ABOVE = 1.5, 4.0   # mean abs border change (0..255) between frames 0.5 s apart


def measure(recording: Path) -> dict:
    if not recording.is_file():
        raise ValueError(f"recording does not exist: {recording}")
    info = recording_info(recording)
    raw = subprocess.run([proc.tool("ffmpeg"), "-v", "error", "-t", str(MAX_S), "-i", str(recording), "-an", "-vf",
                          f"fps={SAMPLE_FPS},scale={W}:{H},format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, H, W).astype(np.float32)
    if len(frames) < 2:
        raise ValueError("recording is too short to measure")
    border = np.ones((H, W), bool)
    border[H // 6: -H // 6, W // 6: -W // 6] = False
    change = float(np.abs(np.diff(frames, axis=0))[:, border].mean())
    return {"width": info["width"], "height": info["height"], "luma_mean": round(float(frames.mean()), 1),
            "border_change": round(change, 2),
            "camera": "static" if change < STILL_BELOW else "moving" if change > MOVING_ABOVE else "slight",
            "headroom_measured": False}


def warnings(measured: dict, need: dict, look: dict) -> list[str]:
    out: list[str] = []
    if "headroom_min_h" in need:
        out.append(f"this editor's language needs headroom >= {need['headroom_min_h']} H; headroom is not measured here "
                   "(it needs a face box): look at the first frame")
    motion = str(need.get("camera_motion", "")).lower()
    if motion:
        wants_still = any(w in motion for w in ("static", "still", "locked", "tripod", "sabit"))
        if wants_still and measured["camera"] == "moving":
            out.append(f"this editor's language needs a {need['camera_motion']} camera; the background of this recording moves "
                       f"(border change {measured['border_change']})")
        elif not wants_still and measured["camera"] == "static":
            out.append(f"this editor's language needs camera motion ({need['camera_motion']}); this recording is static")
    if "luma_mean" in look and measured["luma_mean"] < look["luma_mean"] - 25:
        out.append(f"this recording is darker than the editor's look (mean luma {measured['luma_mean']} vs {look['luma_mean']}); "
                   "plan a grade that raises exposure")
    elif "luma_mean" in look and measured["luma_mean"] > look["luma_mean"] + 25:
        out.append(f"this recording is brighter than the editor's look (mean luma {measured['luma_mean']} vs {look['luma_mean']}); "
                   "plan a grade that lowers exposure")
    if need.get("light"):
        out.append(f"light requirement to check by eye: {need['light']} (measured mean luma {measured['luma_mean']})")
    return out

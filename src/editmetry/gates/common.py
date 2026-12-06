"""Shared helpers of the finished-video gates: probe, ffmpeg frame streams, result record.

A gate function returns a dict made by result(): {name, status: passed|failed|skipped, summary, numbers, reasons, ...extra}.
"skipped" means the gate could not measure (a model or a stream is missing): it is never a pass.
"""
from __future__ import annotations

import os
import subprocess
from typing import Iterator

import numpy as np

from editmetry import proc

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"


def result(name: str, status: str, summary: str, numbers: dict | None = None, reasons: list[str] | None = None, **extra) -> dict:
    d = {"name": name, "status": status, "summary": summary, "numbers": numbers or {}, "reasons": reasons or []}
    d.update(extra)
    return d


def ts(t: float) -> str:
    return "%d:%05.2f" % (int(t // 60), t - 60 * int(t // 60))


def ffmpeg_bytes(args: list, stdin: bytes | None = None, timeout: float = 600) -> bytes:
    """run ffmpeg and return its raw stdout (binary); raises proc.ProcError on failure"""
    cmd = [proc.tool("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", *[os.fspath(a) for a in args]]
    p = proc.popen(cmd, stdin=subprocess.PIPE if stdin is not None else None, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = p.communicate(input=stdin, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        p.kill()
        p.communicate()
        raise proc.ProcError(cmd, None, f"timed out after {timeout} s") from e
    if p.returncode:
        raise proc.ProcError(cmd, p.returncode, " | ".join(err.decode("utf-8", "replace").strip().splitlines()[-6:]))
    return out


def probe(video) -> dict:
    """{'duration', 'video': {...}|None, 'audio': {...}|None}; durations in seconds (stream duration, else format duration)"""
    j = proc.ffprobe_json(video, entries="stream=index,codec_type,duration,start_time,width,height,r_frame_rate,avg_frame_rate,nb_frames:format=duration")
    fmt = float(j.get("format", {}).get("duration") or "nan")
    out: dict = {"duration": fmt, "video": None, "audio": None}
    for s in j.get("streams", []):
        k = {"duration": float(s["duration"]) if s.get("duration") not in (None, "N/A") else fmt,
             "start": float(s.get("start_time") or 0.0), "w": s.get("width"), "h": s.get("height"),
             "frames": int(s["nb_frames"]) if str(s.get("nb_frames") or "").isdigit() else None}
        fr = s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1"
        a, b = fr.split("/")
        k["fps"] = float(a) / float(b) if float(b) else 0.0
        if s.get("codec_type") == "video" and out["video"] is None:
            out["video"] = k
        elif s.get("codec_type") == "audio" and out["audio"] is None:
            out["audio"] = k
    return out


def analysis_size(w: int, h: int, long_side: int = 192) -> tuple[int, int]:
    """small analysis size with the frame's aspect ratio (192x108 for 16:9, 108x192 for 9:16)"""
    if not w or not h:
        return long_side, round(long_side * 9 / 16)
    if w >= h:
        return long_side, max(2, round(long_side * h / w))
    return max(2, round(long_side * w / h)), long_side


def frames(video, fps: float, w: int, h: int, pix: str = "gray", start: float | None = None, length: float | None = None) -> Iterator[tuple[float, np.ndarray]]:
    """stream decoded frames (t_seconds, ndarray) at `fps`, scaled to w x h; pix 'gray' -> (h,w), 'rgb24' -> (h,w,3)"""
    cmd = [proc.tool("ffmpeg"), "-v", "error", "-nostdin"]
    if start:
        cmd += ["-ss", str(start)]
    cmd += ["-i", os.fspath(video)]
    if length:
        cmd += ["-t", str(length)]
    cmd += ["-vf", f"fps={fps},scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", pix, "-"]
    p = proc.popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = w * h * (3 if pix == "rgb24" else 1)
    i = 0
    try:
        while True:
            b = p.stdout.read(n)
            if len(b) < n:
                break
            a = np.frombuffer(b, np.uint8)
            yield (start or 0.0) + i / fps, (a.reshape(h, w, 3) if pix == "rgb24" else a.reshape(h, w))
            i += 1
    finally:
        try:
            p.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        if p.poll() is None:
            p.kill()          # our own ffmpeg, by handle
        p.wait()


def _grab(video, t: float, w: int, h: int) -> np.ndarray | None:
    try:
        raw = ffmpeg_bytes(["-ss", f"{max(0.0, t):.3f}", "-i", video, "-frames:v", "1", "-vf", f"scale={w}:{h}",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], timeout=120)
    except proc.ProcError:
        return None
    if len(raw) < w * h * 3:
        return None
    return np.frombuffer(raw[:w * h * 3], np.uint8).reshape(h, w, 3).copy()


def frame_at(video, t: float, w: int | None = None, h: int | None = None) -> np.ndarray | None:
    """one RGB frame at second t, native size (or scaled): ndarray (h, w, 3) or None"""
    if w is None or h is None:
        pr = probe(video)["video"]
        w, h = pr["w"], pr["h"]
    img = _grab(video, t, w, h)
    if img is None:
        # seeking past the last frame's timestamp returns nothing: step back a little (twice) before giving up
        for back in (0.15, 0.4):
            if t - back >= 0:
                img = _grab(video, t - back, w, h)
                if img is not None:
                    return img
    return img


def stretches(flags: list[bool], step: float, min_s: float = 0.0) -> list[tuple[float, float]]:
    """list of booleans sampled every `step` s -> [(start, end)] stretches of True lasting >= min_s"""
    out = []
    start = None
    for i, b in enumerate(flags):
        if b and start is None:
            start = i * step
        if not b and start is not None:
            out.append((start, i * step))
            start = None
    if start is not None:
        out.append((start, len(flags) * step))
    return [(a, b) for a, b in out if b - a >= min_s - 1e-9]

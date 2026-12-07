"""Frame-exact recording reads shared by apply and person matting."""
from __future__ import annotations

import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

from editclone import proc


def recording_info(path: Path) -> dict[str, Any]:
    """Return the video facts apply needs without changing the recording."""
    payload = proc.ffprobe_json(path, entries="stream=codec_type,width,height,r_frame_rate,avg_frame_rate:format=duration")
    streams = payload.get("streams", [])
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"the recording has no video stream: {path}")
    rate = video.get("r_frame_rate") or video.get("avg_frame_rate") or "0/1"
    fps = float(Fraction(rate)) if rate and rate != "0/0" else 0.0
    if fps <= 0:
        raise ValueError(f"cannot read the recording's frame rate: {path}")
    return {
        "width": int(video["width"]),
        "height": int(video["height"]),
        "fps": fps,
        "duration_s": float(payload.get("format", {}).get("duration") or 0.0),
        "has_audio": any(item.get("codec_type") == "audio" for item in streams),
    }


class FrameReader:
    """Decode once, forward only, scaled and centre-cropped to output RGB."""

    def __init__(self, path: Path, width: int, height: int):
        self.width, self.height = width, height
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos+accurate_rnd+full_chroma_int:"
            f"in_color_matrix=bt709:in_range=tv:out_range=full,crop={width}:{height},format=rgb24"
        )
        self.proc = proc.popen(
            [proc.tool("ffmpeg"), "-v", "error", "-nostdin", "-i", path, "-vf", vf, "-f", "rawvideo", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.index = -1
        self.current: np.ndarray | None = None

    def get(self, n: int) -> np.ndarray:
        if n < self.index:
            raise ValueError("kept ranges must move forward through the recording")
        size = self.width * self.height * 3
        while self.index < n:
            buffer = self.proc.stdout.read(size) if self.proc.stdout else b""
            if len(buffer) < size:
                if self.current is None:
                    raise ValueError("the recording has no decodable frames")
                return self.current
            self.current = np.frombuffer(buffer, np.uint8).reshape(self.height, self.width, 3)
            self.index += 1
        assert self.current is not None
        return self.current

    def close(self) -> None:
        if self.proc.stdout:
            self.proc.stdout.close()
        self.proc.kill()
        self.proc.wait()

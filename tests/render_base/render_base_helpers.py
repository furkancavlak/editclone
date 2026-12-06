from __future__ import annotations

import json
import math
import os
import subprocess
from pathlib import Path

import cv2
import numpy as np

from editclone import cache, proc


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def timeline_for(raw: Path, *, width: int, height: int, fps: float, has_audio: bool = True) -> dict:
    return {
        "schema": "editmetry.timeline/v1",
        "raw": {
            "path": os.fspath(raw.resolve()),
            "sha256": cache.file_sha256(raw),
            "fps": fps,
            "width": width,
            "height": height,
            "frames": int(round(20.0 * fps)),
            "has_audio": has_audio,
        },
        "output": {"width": 1080, "height": 1920, "fps": 30, "frames": 240},
        "crop": {"mode": "center", "x_norm": 0.5},
        "segments": [
            {"id": "s1", "raw_start_s": 0.5, "raw_end_s": 3.0, "out_start_f": 0, "out_end_f": 75},
            {"id": "s2", "raw_start_s": 4.0, "raw_end_s": 7.0, "out_start_f": 75, "out_end_f": 165},
            {"id": "s3", "raw_start_s": 10.0, "raw_end_s": 12.5, "out_start_f": 165, "out_end_f": 240},
        ],
        "events": [
            {
                "id": "e1",
                "track": "video.transform",
                "type": "punch_in",
                "out_start_f": 15,
                "out_end_f": 60,
                "params": {"scale": 1.12, "ramp_f": 6, "anchor_norm": [0.5, 0.42]},
                "suggestion": False,
            },
            {
                "id": "e2",
                "track": "video.transform",
                "type": "slow_push",
                "out_start_f": 180,
                "out_end_f": 235,
                "params": {"scale": 1.06, "anchor_norm": [0.5, 0.42]},
                "suggestion": False,
            },
        ],
        "captions": [],
    }


def probe(path: Path) -> dict:
    return proc.ffprobe_json(
        path,
        entries=(
            "stream=codec_name,codec_type,pix_fmt,width,height,r_frame_rate,avg_frame_rate,"
            "nb_frames,sample_rate,channels,duration,duration_ts,time_base:format=duration"
        ),
    )


def extract_frame(video: Path, index: int, out_dir: Path, name: str) -> np.ndarray:
    destination = out_dir / f"{name}-{index}.png"
    proc.ffmpeg(
        [
            "-loglevel",
            "error",
            "-i",
            video,
            "-vf",
            f"select=eq(n\\,{index})",
            "-frames:v",
            "1",
            destination,
        ]
    )
    # OpenCV's Windows path codec cannot reliably open non-ASCII file names.
    frame = cv2.imdecode(np.fromfile(destination, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert frame is not None
    return frame


def all_luma(video: Path, width: int = 54, height: int = 96) -> np.ndarray:
    command = [
        proc.tool("ffmpeg"),
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        os.fspath(video),
        "-vf",
        f"scale={width}:{height},format=gray",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    ]
    process = proc.popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stdout, stderr = process.communicate(timeout=120)
    if process.returncode:
        raise proc.ProcError(command, process.returncode, stderr.decode("utf-8", "replace"))
    return np.frombuffer(stdout, dtype=np.uint8).reshape(-1, height, width)


def expected_crop(frame: np.ndarray) -> np.ndarray:
    height, width = frame.shape[:2]
    ratio = 9.0 / 16.0
    if width / height > ratio:
        crop_width = int(math.floor(height * ratio / 2.0) * 2)
        x = (width - crop_width) // 2
        x -= x % 2
        frame = frame[:, x : x + crop_width]
    elif width / height < ratio:
        crop_height = int(math.floor(width / ratio / 2.0) * 2)
        y = (height - crop_height) // 2
        y -= y % 2
        frame = frame[y : y + crop_height]
    return cv2.resize(frame, (1080, 1920), interpolation=cv2.INTER_LANCZOS4)


def mad(first: np.ndarray, second: np.ndarray) -> float:
    return float(np.mean(np.abs(first.astype(np.int16) - second.astype(np.int16))))


def estimated_scale(source: np.ndarray, rendered: np.ndarray) -> float:
    gray_source = cv2.cvtColor(source, cv2.COLOR_BGR2GRAY)
    gray_rendered = cv2.cvtColor(rendered, cv2.COLOR_BGR2GRAY)
    detector = cv2.ORB_create(nfeatures=6000, fastThreshold=7)
    points_source, descriptors_source = detector.detectAndCompute(gray_source, None)
    points_rendered, descriptors_rendered = detector.detectAndCompute(gray_rendered, None)
    assert descriptors_source is not None and descriptors_rendered is not None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(descriptors_source, descriptors_rendered, k=2)
    good = [pair[0] for pair in pairs if len(pair) == 2 and pair[0].distance < 0.72 * pair[1].distance]
    assert len(good) >= 12
    source_points = np.float32([points_source[item.queryIdx].pt for item in good])
    rendered_points = np.float32([points_rendered[item.trainIdx].pt for item in good])
    matrix, inliers = cv2.estimateAffinePartial2D(
        source_points,
        rendered_points,
        method=cv2.RANSAC,
        ransacReprojThreshold=2.0,
    )
    assert matrix is not None and inliers is not None and int(inliers.sum()) >= 8
    return float(np.hypot(matrix[0, 0], matrix[0, 1]))

"""Person-matting backends: MODNet, MediaPipe, then a plain-card sentinel."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from editclone import cache, paths

PROCESSOR_VERSION = "matte-rgb-v1"


class Backend(Protocol):
    name: str
    model_sha256: str
    provider: str

    def matte(self, rgb: np.ndarray, timestamp_ms: int) -> np.ndarray: ...


def manifest() -> dict:
    return json.loads((paths.repo_root() / "models" / "matte-manifest.json").read_text(encoding="utf-8"))


def model_dir() -> Path:
    override = paths.setting("MATTE_MODELS")
    return Path(override).expanduser() if override else Path.home() / ".editclone" / "models" / "matte"


def model_path(name: str) -> Path:
    return model_dir() / manifest()["models"][name]["file"]


def valid_model(name: str) -> tuple[bool, str]:
    info = manifest()["models"][name]
    path = model_path(name)
    if not path.is_file():
        return False, f"missing: {path}"
    if path.stat().st_size != int(info["bytes"]):
        return False, f"wrong size: {path}"
    if cache.file_sha256(path) != info["sha256"]:
        return False, f"wrong sha256: {path}"
    return True, str(path)


def _modnet_size(height: int, width: int, ref: int = 512) -> tuple[int, int]:
    if max(height, width) < ref or min(height, width) > ref:
        if width >= height:
            rh, rw = ref, int(width / height * ref)
        else:
            rw, rh = ref, int(height / width * ref)
    else:
        rh, rw = height, width
    return max(32, rh - rh % 32), max(32, rw - rw % 32)


class ModNet:
    name = "modnet"

    def __init__(self, device: str = "auto"):
        ok, why = valid_model("modnet")
        if not ok:
            raise RuntimeError(why)
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError("onnxruntime is not installed") from exc
        available = ort.get_available_providers()
        if device == "cuda" and "CUDAExecutionProvider" not in available:
            raise RuntimeError("CUDAExecutionProvider is not available")
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if device in ("auto", "cuda") else ["CPUExecutionProvider"]
        providers = [item for item in providers if item in available]
        self.session = ort.InferenceSession(str(model_path("modnet")), providers=providers)
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name
        self.provider = self.session.get_providers()[0]
        self.model_sha256 = manifest()["models"]["modnet"]["sha256"]

    def matte(self, rgb: np.ndarray, timestamp_ms: int) -> np.ndarray:
        del timestamp_ms
        height, width = rgb.shape[:2]
        rh, rw = _modnet_size(height, width)
        image = cv2.resize(rgb, (rw, rh), interpolation=cv2.INTER_AREA).astype(np.float32)
        image = (image - 127.5) / 127.5
        tensor = np.transpose(image, (2, 0, 1))[None]
        result = self.session.run([self.output_name], {self.input_name: tensor})[0]
        matte = np.clip(np.squeeze(result), 0.0, 1.0)
        return cv2.resize(matte, (width, height), interpolation=cv2.INTER_LINEAR)


class MediaPipe:
    name = "mediapipe"

    def __init__(self, device: str = "auto"):
        del device  # MediaPipe Tasks chooses its CPU delegate in this deterministic path.
        ok, why = valid_model("mediapipe")
        if not ok:
            raise RuntimeError(why)
        try:
            import mediapipe as mp
            from mediapipe.tasks import python
            from mediapipe.tasks.python import vision
        except ImportError as exc:
            raise RuntimeError("mediapipe is not installed") from exc
        options = vision.ImageSegmenterOptions(
            base_options=python.BaseOptions(model_asset_path=str(model_path("mediapipe"))),
            running_mode=vision.RunningMode.VIDEO,
            output_confidence_masks=True,
            output_category_mask=False,
        )
        self._mp, self.segmenter = mp, vision.ImageSegmenter.create_from_options(options)
        self.provider = "MediaPipe Tasks CPU"
        self.model_sha256 = manifest()["models"]["mediapipe"]["sha256"]

    def matte(self, rgb: np.ndarray, timestamp_ms: int) -> np.ndarray:
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
        result = self.segmenter.segment_for_video(image, timestamp_ms)
        if not result.confidence_masks:
            raise RuntimeError("MediaPipe returned no confidence mask")
        mask = np.asarray(result.confidence_masks[0].numpy_view(), dtype=np.float32)
        if mask.ndim == 3:
            mask = mask[..., 0]
        return np.clip(mask, 0.0, 1.0)


@dataclass
class PlainCard:
    reason: str
    name: str = "plain_card"
    model_sha256: str = ""
    provider: str = "none"

    def matte(self, rgb: np.ndarray, timestamp_ms: int) -> np.ndarray:
        del timestamp_ms
        return np.zeros(rgb.shape[:2], dtype=np.float32)


def choose(requested: str = "auto", device: str = "auto", fallback: str = "plain_card") -> tuple[Backend, list[str]]:
    """Pick a backend without downloading. Auto is MODNet -> MediaPipe -> plain card."""
    names = ["modnet", "mediapipe"] if requested == "auto" else [requested]
    failures: list[str] = []
    for name in names:
        try:
            return (ModNet(device) if name == "modnet" else MediaPipe(device)), failures
        except (RuntimeError, OSError, ValueError) as exc:
            failures.append(f"{name}: {exc}")
    reason = "; ".join(failures) or "no matting backend requested"
    if fallback == "error":
        raise RuntimeError(reason)
    return PlainCard(reason), failures

"""Synthetic inputs for the apply tests: a recording whose frames say their own number, and a tiny library whose
effects implement recipe/apply.py directly. No owner footage, no reference pixels."""
from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import numpy as np

from editclone import proc
from editclone.paths import schemas_dir

RAW_FPS = 25
RAW_W, RAW_H = 216, 384
RAW_FRAMES = 100          # 4 s

BOX_RECIPE = '''import numpy as np


class Box:
    stage = "overlay"

    def __init__(self, ctx, placement):
        self.start_f = placement["at_f"]
        self.end_f = placement["until_f"] or ctx.frames
        p = {"size": 20, "color": [255, 255, 255], **placement["params"]}
        self.size = int(p["size"])
        self.color = np.array(p["color"], np.uint8)

    def prepare(self):
        return None

    def frame(self, f, picture):
        out = picture.copy()
        h, w = out.shape[:2]
        s = self.size // 2
        out[h // 2 - s:h // 2 + s, w // 2 - s:w // 2 + s] = self.color
        return out


def make(ctx, placement):
    return Box(ctx, placement)
'''

ZOOM_RECIPE = '''import cv2
import numpy as np


class Zoom:
    stage = "transform"

    def __init__(self, ctx, placement):
        self.start_f = placement["at_f"]
        self.end_f = placement["until_f"] or ctx.frames
        self.scale = float(placement["params"].get("scale", 2.0))

    def prepare(self):
        return None

    def frame(self, f, picture):
        h, w = picture.shape[:2]
        s = self.scale
        m = np.float32([[s, 0, w / 2 - s * w / 2], [0, s, h / 2 - s * h / 2]])
        return cv2.warpAffine(picture, m, (w, h), flags=cv2.INTER_NEAREST)


def make(ctx, placement):
    return Zoom(ctx, placement)
'''


def code_levels(k: int) -> tuple[int, int]:
    """Grey levels of the left and right half of raw frame k (tens and units of k)."""
    return 20 + (k // 10) * 20, 20 + (k % 10) * 20


def decode_levels(left: float, right: float) -> int:
    return int(round((left - 20) / 20)) * 10 + int(round((right - 20) / 20))


def make_recording(path: Path) -> Path:
    frames = []
    for k in range(RAW_FRAMES):
        img = np.zeros((RAW_H, RAW_W, 3), np.uint8)
        left, right = code_levels(k)
        img[:, : RAW_W // 2] = left
        img[:, RAW_W // 2 :] = right
        frames.append(img.tobytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [proc.tool("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{RAW_W}x{RAW_H}", "-r", str(RAW_FPS), "-i", "-",
               "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={RAW_FRAMES / RAW_FPS}",
               "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-shortest", str(path)]
    subprocess.run(command, input=b"".join(frames), check=True, capture_output=True)
    return path


def read_frames(path: Path, width: int, height: int) -> np.ndarray:
    data = subprocess.run([proc.tool("ffmpeg"), "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                          capture_output=True, check=True).stdout
    return np.frombuffer(data, np.uint8).reshape(-1, height, width, 3)


def _effect_json(name: str, kind: str) -> dict:
    doc = json.loads((schemas_dir() / "examples" / "effect.valid.json").read_text(encoding="utf-8"))
    doc = copy.deepcopy(doc)
    doc.update({"name": name, "title": name.replace("-", " ").title(), "summary": f"Synthetic {kind} for tests.",
                "kind": kind, "params": {"type": "object"}, "defaults": {}})
    return doc


def make_effect(library: Path, name: str, kind: str, recipe: str) -> Path:
    record = library / "effects" / name
    (record / "recipe").mkdir(parents=True, exist_ok=True)
    (record / "effect.json").write_text(json.dumps(_effect_json(name, kind), indent=1), encoding="utf-8")
    (record / "recipe" / "apply.py").write_text(recipe, encoding="utf-8")
    (record / "notes.md").write_text(f"# {name}\n\n## Where the editor uses it\n- Synthetic: on every test frame.\n", encoding="utf-8")
    (record / "preview.mp4").write_bytes(b"not a real video, only has to exist")
    (record / "match.json").write_text(json.dumps({"rounds": 1}), encoding="utf-8")
    return record


def make_library(root: Path) -> Path:
    library = root / "library"
    make_effect(library, "box-overlay", "overlay", BOX_RECIPE)
    make_effect(library, "zoom-two", "transform", ZOOM_RECIPE)
    return library


def make_words(path: Path) -> Path:
    words = {"schema": "editmetry.words/v1", "source_sha256": "a" * 64, "language": "en", "model": "synthetic",
             "words": [{"i": 0, "text": "one", "start_s": 0.5, "end_s": 0.8, "prob": 0.9},
                       {"i": 1, "text": "gone", "start_s": 1.7, "end_s": 1.9, "prob": 0.9},
                       {"i": 2, "text": "three,", "start_s": 2.5, "end_s": 2.9, "prob": 0.9}]}
    path.write_text(json.dumps(words), encoding="utf-8")
    return path


def plan_doc(recording: Path, words: Path, library: Path, placements: list[dict], **extra) -> dict:
    doc = {
        "schema": "editmetry.apply-plan/v1",
        "recording": {"path": str(recording), "words": str(words)},
        "output": {"width": RAW_W, "height": RAW_H, "fps": 30, "loudness_lufs": None},
        "keep": [{"raw_start_s": 0.0, "raw_end_s": 1.6}, {"raw_start_s": 2.0, "raw_end_s": 3.2}],
        "library": str(library),
        "editor": None,
        "overrides": None,
        "placements": placements,
    }
    doc.update(extra)
    return doc


def write_plan(path: Path, doc: dict) -> Path:
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return path

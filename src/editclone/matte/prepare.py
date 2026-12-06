"""Prepare and cache frame-exact grayscale mattes for an apply plan."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

from editclone import cache, paths, proc
from editclone.apply import plan as plan_mod
from editclone.apply.reader import FrameReader, recording_info
from editclone.matte import backends
from editclone.schema import check as schema_check


def _mask_files(folder: Path) -> list[Path]:
    return sorted((folder / "masks").glob("raw-*.png"))


def _read_gray(path: Path) -> np.ndarray | None:
    try:
        data = np.frombuffer(path.read_bytes(), dtype=np.uint8)
    except OSError:
        return None
    return cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)


def _write_gray(path: Path, image: np.ndarray) -> None:
    ok, data = cv2.imencode(".png", image, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    if not ok:
        raise OSError(f"could not encode matte {path.name}")
    path.write_bytes(data.tobytes())


def _complete(folder: Path) -> bool:
    meta = folder / "matte.json"
    if not meta.is_file():
        return False
    try:
        doc = json.loads(meta.read_text(encoding="utf-8"))
        schema_check(doc, "matte")
        files = {item["file"] for item in doc["frames"]}
        return len(files) == doc["unique_masks"] and all((folder / name).is_file() for name in files)
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return False


@dataclass
class MatteRun:
    folder: Path | None
    document: dict[str, Any]
    fallback_reason: str = ""
    _last_file: str = ""
    _last_mask: np.ndarray | None = None

    @property
    def used(self) -> str:
        return str(self.document["backend"]["used"])

    def matte_at(self, f: int) -> np.ndarray | None:
        if self.used == "plain_card" or self.folder is None:
            return None
        item = self.document["frames"][f]
        name = item["file"]
        if name != self._last_file:
            mask = _read_gray(self.folder / name)
            if mask is None:
                raise ValueError(f"matte cache is missing {name}")
            self._last_file, self._last_mask = name, mask.astype(np.float32) / 255.0
        return self._last_mask

    def log(self) -> dict[str, Any]:
        return {
            "requested": self.document["backend"]["requested"],
            "used": self.used,
            "provider": self.document["backend"]["provider"],
            "reason": self.fallback_reason,
            "cache_key": self.document.get("cache_key"),
            "unique_masks": self.document.get("unique_masks", 0),
            "bytes": self.document.get("bytes", 0),
        }


def _fallback(request: dict, reason: str, width: int, height: int, fps: int, frames: int) -> MatteRun:
    doc = {
        "schema": "editmetry.matte/v1",
        "source_sha256": "0" * 64,
        "output": {"width": width, "height": height, "fps": fps, "frames": frames},
        "backend": {"requested": request.get("backend", "auto"), "used": "plain_card", "provider": "none", "model_sha256": None},
        "processor": backends.PROCESSOR_VERSION,
        "unique_masks": 0,
        "bytes": 0,
        "frames": [],
    }
    return MatteRun(None, doc, reason)


def prepare_for_apply(
    recording: Path,
    tm: plan_mod.TimeMap,
    raw_fps: float,
    width: int,
    height: int,
    request: dict[str, Any],
    *,
    cache_root: Path | None = None,
    backend_factory: Callable[[str, str, str], tuple[Any, list[str]]] = backends.choose,
    reader_factory: Callable[[Path, int, int], Any] = FrameReader,
) -> MatteRun:
    """Return a complete cache entry, or one plain-card result for the whole scene."""
    requested = str(request.get("backend", "auto"))
    device = str(request.get("device", "auto"))
    fallback = str(request.get("fallback", "plain_card"))
    try:
        backend, failures = backend_factory(requested, device, fallback)
    except (RuntimeError, OSError, ValueError) as exc:
        if fallback == "error":
            raise ValueError(f"person matting failed: {exc}") from exc
        return _fallback(request, str(exc), width, height, tm.fps, tm.frames)
    if backend.name == "plain_card":
        return _fallback(request, getattr(backend, "reason", "; ".join(failures)), width, height, tm.fps, tm.frames)

    source_sha = cache.file_sha256(recording)
    mapping = [tm.raw_frame(f, raw_fps) for f in range(tm.frames)]
    key = cache.key(
        "matte-cache-v1",
        source_sha,
        backend.model_sha256,
        backends.PROCESSOR_VERSION,
        backend.provider,
        width,
        height,
        tm.fps,
        tm.to_json(),
    )
    root = paths.ensure_dir(cache_root or paths.cache_dir() / "matte")
    target = root / key
    if _complete(target):
        return MatteRun(target, json.loads((target / "matte.json").read_text(encoding="utf-8")))

    temp = Path(tempfile.mkdtemp(prefix=f".{key}-", dir=root))
    masks = temp / "masks"
    masks.mkdir()
    reader = reader_factory(recording, width, height)
    frame_rows: list[dict[str, Any]] = []
    made: dict[int, str] = {}
    try:
        for f, raw_f in enumerate(mapping):
            name = made.get(raw_f)
            if name is None:
                rgb = np.asarray(reader.get(raw_f))
                matte = backend.matte(rgb, int(round(f * 1000 / tm.fps)))
                if matte.shape != (height, width) or not np.isfinite(matte).all():
                    raise ValueError(f"backend returned invalid matte at output frame {f}")
                name = f"masks/raw-{raw_f:08d}.png"
                _write_gray(temp / name, np.clip(matte * 255.0 + 0.5, 0, 255).astype(np.uint8))
                made[raw_f] = name
            frame_rows.append({"out_f": f, "raw_f": raw_f, "file": name})
    except Exception as exc:
        if fallback == "error":
            raise
        shutil.rmtree(temp, ignore_errors=True)
        return _fallback(request, f"{backend.name}: {exc}", width, height, tm.fps, tm.frames)
    finally:
        reader.close()

    total = sum(path.stat().st_size for path in masks.glob("*.png"))
    doc = {
        "schema": "editmetry.matte/v1",
        "source_sha256": source_sha,
        "output": {"width": width, "height": height, "fps": tm.fps, "frames": tm.frames},
        "backend": {"requested": requested, "used": backend.name, "provider": backend.provider, "model_sha256": backend.model_sha256},
        "processor": backends.PROCESSOR_VERSION,
        "cache_key": key,
        "unique_masks": len(made),
        "bytes": total,
        "frames": frame_rows,
    }
    schema_check(doc, "matte")
    (temp / "matte.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    if target.exists() and not _complete(target):
        # Producers write only unique temp folders and publish a fully validated tree atomically.
        # Therefore an incomplete public target is stale, never another producer's working directory.
        shutil.rmtree(target)
    try:
        os.replace(temp, target)
    except FileExistsError:
        if not _complete(target):
            raise ValueError(f"incomplete matte cache entry: {target}")
    finally:
        if temp.exists():
            shutil.rmtree(temp, ignore_errors=True)
    return MatteRun(target, doc)


def prepare_plan(plan_path: Path, out_dir: Path, backend: str | None = None, device: str | None = None) -> MatteRun:
    plan = plan_mod.load_plan(plan_path)
    configs = [item.get("matte") for item in plan["placements"] if item.get("matte")]
    request = dict(configs[0] if configs else {"backend": "auto", "device": "auto", "fallback": "plain_card"})
    if backend:
        request["backend"] = backend
    if device:
        request["device"] = device
    recording = Path(plan["recording"]["path"])
    info = recording_info(recording)
    output = plan["output"]
    tm = plan_mod.TimeMap(plan["keep"], output["fps"], output.get("frames"))
    run = prepare_for_apply(recording, tm, info["fps"], output["width"], output["height"], request, cache_root=out_dir.parent / ".matte-cache")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "matte.json").write_text(json.dumps(run.document, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    if run.folder:
        masks = out_dir / "masks"
        masks.mkdir(exist_ok=True)
        for source in _mask_files(run.folder):
            target = masks / source.name
            if not target.exists():
                try:
                    os.link(source, target)
                except OSError:
                    shutil.copy2(source, target)
    return run


def main(args: Any) -> int:
    if args.step != "prepare":
        return 2
    try:
        run = prepare_plan(Path(args.plan_json), Path(args.out), args.backend, args.device)
    except (ValueError, OSError, proc.ProcError) as exc:
        print(f"editclone: matte failed: {str(exc).splitlines()[0]} / kişi ayırma başarısız", file=sys.stderr)
        return 1
    print(Path(args.out) / "matte.json")
    print(f"MATTE: {run.used.upper()} ({run.document.get('bytes', 0)} bytes)")
    return 0

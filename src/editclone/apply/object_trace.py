"""Collect isolated RGBA samples only inside the approved check windows."""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from editclone import cache, schema
from editclone.learn.tiles import crop_box


def window(check: dict, frames: int) -> range:
    margin = 3 if check["kind"] == "pop_in" else 0
    return range(max(0, check["start_f"] - margin), min(frames, check["end_f"] + margin))


def objects(check: dict) -> list[tuple[str, str]]:
    items = [(check["placement"], check["object"])]
    if check["kind"] == "z_order":
        items.append((check.get("behind_placement", check["placement"]), check["behind"]))
    return items


def validate(checks: list[dict], placements: set[str], frames: int, width: int, height: int) -> None:
    for check in checks:
        crop_box(width, height, tuple(check["roi"]))
        if not 0 <= check["start_f"] < check["end_f"] <= frames:
            raise ValueError("visual check outside the output")
        if any(p not in placements for p, _ in objects(check)):
            raise ValueError("unknown visual check placement")
        if len(set(objects(check))) != len(objects(check)):
            raise ValueError("z_order requires two distinct objects")
        for a, b in check.get("allow_overlap", []):
            if not check["start_f"] <= a < b <= check["end_f"]:
                raise ValueError("allowed overlap outside the check window")


class ObjectTrace:
    def __init__(self, out: Path, checks: list[dict], ctx):
        self.directory = out / "object-trace"
        self.directory.mkdir(exist_ok=True)
        self.checks = checks
        self.ctx = ctx
        self.samples: list[dict] = []

    def capture(self, f: int, active: list) -> None:
        for index, check in enumerate(self.checks):
            if f not in window(check, self.ctx.frames):
                continue
            for layer, (placement, name) in enumerate(objects(check)):
                sample = None
                for p, renderer in active:
                    if p["id"] == placement:
                        provider = getattr(renderer, "object_layer", None)
                        if provider:
                            sample = provider(f, name)
                    elif sample is not None and renderer.stage in ("source", "transform", "transition"):
                        transform = getattr(renderer, "transform_layer", None)
                        sample = transform(f, sample) if transform else None
                if sample is None:
                    continue
                if sample.shape != (self.ctx.height, self.ctx.width, 4) or sample.dtype != np.uint8:
                    raise ValueError("object_layer must return a canvas-sized uint8 straight RGBA layer")
                x, y, r, b = crop_box(self.ctx.width, self.ctx.height, tuple(check["roi"]))
                png = cv2.cvtColor(sample[y:b, x:r], cv2.COLOR_RGBA2BGRA)
                ok, data = cv2.imencode(".png", png)
                if not ok:
                    raise ValueError("could not encode object trace")
                path = self.directory / f"{index}-{layer}-{f}.png"
                path.write_bytes(data.tobytes())
                self.samples.append(dict(check=index, layer=layer, f=f, image=path.name, sha256=cache.file_sha256(path)))

    def finish(self, plan_digest: str, final: Path) -> dict:
        video_digest = cache.file_sha256(final)
        doc = dict(schema="editmetry.object-trace/v1", plan_sha256=plan_digest, video_sha256=video_digest,
                   checks=self.checks, samples=self.samples)
        schema.check(doc, "object-trace")
        path = self.directory / "trace.json"
        path.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        return dict(video_sha256=video_digest, object_trace="object-trace/trace.json",
                    trace_sha256=cache.file_sha256(path), visual_checks=self.checks)

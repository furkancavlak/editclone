"""Small deterministic runner used by native HyperFrames effect recipes."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from editclone import proc
from editclone.apply.plan import apply_set, deep_merge
from editclone.apply.recipe import ApplyContext, recipe_files_key


def _script_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


class HyperFramesOverlay:
    stage = "overlay"

    def __init__(self, ctx: ApplyContext, placement: dict, recipe_dir: Path, defaults: dict[str, Any]):
        self.ctx, self.placement, self.recipe_dir = ctx, placement, recipe_dir
        self.start_f = int(placement["at_f"])
        self.end_f = int(placement.get("until_f") or ctx.frames)
        self.params = deep_merge(defaults, placement.get("params", {}))
        apply_set(self.params, placement.get("set"))
        self.params.update({"size": ctx.size, "fps": ctx.fps, "start_f": self.start_f, "duration_f": self.end_f - self.start_f})
        self.files: list[Path] = []

    def _project(self, folder: Path) -> Path:
        project = folder / "project"
        project.mkdir(parents=True, exist_ok=True)
        duration = self.params["duration_f"] / self.ctx.fps
        for name in ("index.html", "scene.js"):
            text = (self.recipe_dir / name).read_text(encoding="utf-8")
            text = text.replace("{{WIDTH}}", str(self.ctx.width)).replace("{{HEIGHT}}", str(self.ctx.height))
            text = text.replace("{{DURATION_S}}", f"{duration:.6f}")
            (project / name).write_text(text, encoding="utf-8", newline="\n")
        (project / "params.js").write_text("window.EDITCLONE_PARAMS=" + _script_json(self.params) + ";\n", encoding="utf-8", newline="\n")
        return project

    def prepare(self) -> None:
        effect = self.placement["effect"]
        expected = self.end_f - self.start_f
        folder, done = self.ctx.layer_dir(effect, recipe_files_key(self.recipe_dir), self.params)
        frames = folder / "frames"
        files = sorted(frames.glob("frame_*.png")) if done else []
        if not done or len(files) != expected:
            self.ctx.fresh(folder)
            project = self._project(folder)
            command = [proc.tool("node"), self.ctx.hyperframes(), "render", project, "--format", "png-sequence",
                       "--output", frames, "--fps", str(self.ctx.fps), "--quality", "looks", "--workers", "auto",
                       "--start", "0", "--end", f"{expected / self.ctx.fps:.6f}"]
            proc.run(command, timeout=1800)
            files = sorted(frames.glob("frame_*.png"))
            if len(files) != expected:
                raise ValueError(f"{effect}: HyperFrames rendered {len(files)} frames, expected {expected}")
            self.ctx.layer_done(folder, {"frames": expected})
        self.files = files

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray:
        rgba = np.asarray(Image.open(self.files[f - self.start_f]).convert("RGBA"), dtype=np.float32) / 255.0
        alpha = rgba[..., 3:4]
        return np.clip((picture.astype(np.float32) / 255.0 * (1.0 - alpha) + rgba[..., :3] * alpha) * 255.0 + 0.5,
                       0, 255).astype(np.uint8)


def make_overlay(ctx: ApplyContext, placement: dict, recipe_dir: Path, defaults: dict[str, Any]) -> HyperFramesOverlay:
    return HyperFramesOverlay(ctx, placement, recipe_dir, defaults)

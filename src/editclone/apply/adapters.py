"""Thin engine adapters for effect records whose recipes predate recipe/apply.py.

Each adapter imports the record's own ``recipe/build.py`` and calls its functions as they are (merged_params,
render_layer, render_frame, PageComposer ...). Nothing in the library is edited. The only re-typed piece is the
light leak's per-frame picture step (scale, blur, screen blend), which lives inline in that recipe's main() and
cannot be imported; it is kept identical to it.

Adapter options (placement["options"]):
  warm-light-leak   flat_after_scale: true -> the incoming shot is not zoomed by the leak (use when a transform
                    such as settle-out-entry drives the zoom, or the incoming picture is a page with its own motion)
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import numpy as np

from editclone.apply.plan import apply_set
from editclone.apply.recipe import ADAPTER_NAMES, ApplyContext, load_module, recipe_files_key


def _require(module: Any, names: tuple[str, ...], effect: str) -> None:
    missing = [name for name in names if not callable(getattr(module, name, None))]
    if missing:
        raise ValueError(f"{effect}: recipe/build.py no longer provides {', '.join(missing)}; the engine adapter needs updating")


def _guard(effect: str, call: Callable[[], Any]) -> Any:
    try:
        return call()
    except SystemExit as exc:  # the recipes exit on a failed render
        raise ValueError(f"{effect}: recipe failed: {exc}") from exc


def _params_file(ctx: ApplyContext, placement: dict, value: dict, suffix: str = "params") -> str:
    folder = ctx.work_dir / "params"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{placement['id']}-{suffix}.json"
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    return str(path)


def _rgba(path: Path) -> np.ndarray:
    from PIL import Image

    return np.asarray(Image.open(path).convert("RGBA")).astype(np.float32) / 255


def _clip_span(ctx: ApplyContext, start: int, end: int) -> tuple[int, int]:
    return max(0, start), min(ctx.frames, end)


class _Base:
    stage = "overlay"
    effect = ""

    def __init__(self, ctx: ApplyContext, placement: dict):
        self.ctx = ctx
        self.placement = placement
        self.recipe_dir = Path(placement["record_dir"]) / "recipe"
        self.module = load_module(self.recipe_dir / "build.py", self.effect.replace("-", "_"))

    def prepare(self) -> None:
        return None


class SettleOutEntry(_Base):
    """settle-out-entry: scale the whole picture along the recipe's curve; with until_f the end scale is held."""

    stage = "transform"
    effect = "settle-out-entry"

    def __init__(self, ctx: ApplyContext, placement: dict):
        super().__init__(ctx, placement)
        m = self.module
        _require(m, ("merged_params", "render_frame", "zoom", "scale_at"), self.effect)
        args = SimpleNamespace(params=_params_file(ctx, placement, placement["params"]), direction=None, duration_f=None,
                               from_scale=None, to_scale=None, curve=None, motion_blur=None, centre=None, size=ctx.size, fps=ctx.fps)
        p = _guard(self.effect, lambda: m.merged_params(args))
        if placement.get("set"):
            apply_set(p, placement["set"])
            curve = p["curve"]
            p["bezier"] = list(curve) if isinstance(curve, list) else p["curves"][curve]
        self.p = p
        self.n = int(p["duration_f"])
        at = int(placement["at_f"])
        until = placement.get("until_f")
        self.start_f, self.end_f = _clip_span(ctx, at, int(until) if until else at + self.n)

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray:
        t = f - int(self.placement["at_f"])
        if t < self.n:
            return self.module.render_frame(picture, self.p, float(t))
        return self.module.zoom(picture, float(self.p["to_scale"]), self.p["centre"])


class WarmLightLeak(_Base):
    """warm-light-leak: at_f is the cut (first frame of the incoming shot); the leak starts cut_f frames earlier."""

    stage = "transition"
    effect = "warm-light-leak"

    def __init__(self, ctx: ApplyContext, placement: dict):
        super().__init__(ctx, placement)
        m = self.module
        _require(m, ("merged_params", "render_layer", "transform_at"), self.effect)
        params = placement["params"]
        args = SimpleNamespace(params=_params_file(ctx, placement, params), size=ctx.size, fps=ctx.fps,
                               duration_f=int(params.get("duration_f") or 0), cut_f=params.get("cut_f"))
        p = _guard(self.effect, lambda: m.merged_params(args))
        apply_set(p, placement.get("set"))
        self.p = p
        tracks = json.loads((self.recipe_dir / "transform.json").read_text(encoding="utf-8"))
        tracks.update(params.get("transform", {}))
        if placement.get("options", {}).get("flat_after_scale"):
            tracks["after"] = [{**key, "scale": 1.0} if "scale" in key else key for key in tracks.get("after", [])]
        self.tracks = tracks
        self.n, self.cut = int(p["duration_f"]), int(p["cut_f"])
        self.first = int(placement["at_f"]) - self.cut
        self.start_f, self.end_f = _clip_span(ctx, self.first, self.first + self.n)
        self.layers: list[np.ndarray] = []

    def prepare(self) -> None:
        folder, done = self.ctx.layer_dir(self.effect, recipe_files_key(self.recipe_dir), self.p)
        frames_dir = folder / "frames"
        if not done:
            self.ctx.fresh(folder)
            hf = self.ctx.hyperframes()
            _guard(self.effect, lambda: self.module.render_layer(self.p, hf, frames_dir))
            self.ctx.layer_done(folder, {"frames": self.n})
        files = sorted(frames_dir.glob("frame_*.png"))
        if len(files) != self.n:
            raise ValueError(f"{self.effect}: cached layer has {len(files)} frames, expected {self.n}")
        for path in files:  # L = layer over black, the recipe's screen-blend input
            rgba = _rgba(path)
            self.layers.append(rgba[..., :3] * rgba[..., 3:4])

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray:
        from PIL import Image, ImageFilter

        i = f - self.first
        width, height = self.ctx.width, self.ctx.height
        keys = self.tracks.get("before" if i < self.cut else "after", [])
        u = i / self.n
        scale = self.module.transform_at(keys, u, "scale") or 1.0
        img = picture
        if abs(scale - 1.0) > 1e-4:  # same resampling as the recipe: PIL affine, bicubic, about the centre
            cx, cy = width / 2, height / 2
            img = np.asarray(Image.fromarray(img).transform((width, height), Image.AFFINE,
                             (1 / scale, 0, cx - cx / scale, 0, 1 / scale, cy - cy / scale), resample=Image.BICUBIC))
        sigma = self.module.transform_at(keys, u, "blur") * height
        if sigma > 0.05:
            img = np.asarray(Image.fromarray(img).filter(ImageFilter.GaussianBlur(sigma)))
        x = img.astype(np.float32) / 255
        return np.clip((1 - (1 - x) * (1 - self.layers[i])) * 255 + 0.5, 0, 255).astype(np.uint8)


class TwoSizeCaptions(_Base):
    """two-size-captions: one transparent caption layer from the recording's words, alpha-over (until_f or the end)."""

    stage = "overlay"
    effect = "two-size-captions"

    def __init__(self, ctx: ApplyContext, placement: dict):
        super().__init__(ctx, placement)
        m = self.module
        _require(m, ("merged_params", "render_layer"), self.effect)
        at = int(placement["at_f"])
        until = placement.get("until_f")
        self.start_f, self.end_f = _clip_span(ctx, at, int(until) if until else ctx.frames)
        shift = self.start_f / ctx.fps
        words = []
        for word in ctx.words:
            if word["end_s"] - shift <= 0 or word["start_s"] >= self.end_f / ctx.fps:
                continue
            words.append({**word, "start_s": round(max(0.0, word["start_s"] - shift), 3), "end_s": round(word["end_s"] - shift, 3)})
        words_file = _params_file(ctx, placement, {"words": words}, "words")
        args = SimpleNamespace(params=_params_file(ctx, placement, placement["params"]), words=words_file, size=ctx.size,
                               fps=ctx.fps, duration_f=self.end_f - self.start_f)
        p = _guard(self.effect, lambda: m.merged_params(args))
        apply_set(p, placement.get("set"))
        self.p = p
        self.files: list[Path] = []

    def prepare(self) -> None:
        folder, done = self.ctx.layer_dir(self.effect, recipe_files_key(self.recipe_dir), self.p)
        frames_dir = folder / "frames"
        expected = self.end_f - self.start_f
        if not done:
            self.ctx.fresh(folder)
            hf = self.ctx.hyperframes()
            _guard(self.effect, lambda: self.module.render_layer(self.p, hf, frames_dir))
            self.ctx.layer_done(folder, {"frames": expected})
        self.files = sorted(frames_dir.glob("frame_*.png"))
        if len(self.files) != expected:
            raise ValueError(f"{self.effect}: caption layer has {len(self.files)} frames, expected {expected}")

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray:
        layer = _rgba(self.files[f - self.start_f])
        alpha = layer[..., 3:4]
        if alpha.max() <= 0:
            return picture
        return np.clip((picture.astype(np.float32) / 255 * (1 - alpha) + layer[..., :3] * alpha) * 255 + 0.5, 0, 255).astype(np.uint8)


class _Page(_Base):
    stage = "source"

    def _params(self, ctx: ApplyContext, placement: dict) -> dict:
        m = self.module
        at = int(placement["at_f"])
        until = placement.get("until_f")
        duration = (int(until) - at) if until else None
        p = _guard(self.effect, lambda: m.merged_params(dict(placement["params"]), ctx.size, ctx.fps, duration))
        apply_set(p, placement.get("set"))
        _guard(self.effect, lambda: m.resolve_timing(p, at / ctx.fps))
        self.start_f, self.end_f = _clip_span(ctx, at, at + int(p["duration_f"]))
        return p


class CardListPage(_Page):
    """card-list-page: the page replaces the picture; the picture so far (the recording) plays inside the card."""

    effect = "card-list-page"

    def __init__(self, ctx: ApplyContext, placement: dict):
        super().__init__(ctx, placement)
        _require(self.module, ("merged_params", "resolve_timing", "render_layers", "PageComposer"), self.effect)
        self.p = self._params(ctx, placement)
        self.composer: Any = None

    def prepare(self) -> None:
        folder, done = self.ctx.layer_dir(self.effect, recipe_files_key(self.recipe_dir), self.p)
        if not done:
            self.ctx.fresh(folder)
            hf = self.ctx.hyperframes()
            _guard(self.effect, lambda: self.module.render_layers(self.p, hf, folder))
            self.ctx.layer_done(folder, {"frames": int(self.p["duration_f"])})
        back = sorted((folder / "back").glob("frame_*.png"))
        fronts = sorted((folder / "front").glob("frame_*.png"))
        if not back or len(fronts) != int(self.p["duration_f"]):
            raise ValueError(f"{self.effect}: cached page layers are incomplete")
        self.composer = self.module.PageComposer(self.p, back[0], fronts)

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray:
        return self.composer.frame(f - self.start_f, picture)


class PathMetaphorPage(_Page):
    """path-metaphor-page: an opaque full-screen page (its camera is inside the page) replaces the picture."""

    effect = "path-metaphor-page"

    def __init__(self, ctx: ApplyContext, placement: dict):
        super().__init__(ctx, placement)
        _require(self.module, ("merged_params", "resolve_timing", "render_page"), self.effect)
        self.p = self._params(ctx, placement)
        self.files: list[Path] = []

    def prepare(self) -> None:
        folder, done = self.ctx.layer_dir(self.effect, recipe_files_key(self.recipe_dir), self.p)
        frames_dir = folder / "frames"
        if not done:
            self.ctx.fresh(folder)
            hf = self.ctx.hyperframes()
            _guard(self.effect, lambda: self.module.render_page(self.p, hf, frames_dir))
            self.ctx.layer_done(folder, {"frames": int(self.p["duration_f"])})
        self.files = sorted(frames_dir.glob("frame_*.png"))
        if len(self.files) != int(self.p["duration_f"]):
            raise ValueError(f"{self.effect}: cached page has {len(self.files)} frames, expected {self.p['duration_f']}")

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray:
        from PIL import Image

        return np.asarray(Image.open(self.files[f - self.start_f]).convert("RGB"))


ADAPTERS: dict[str, Callable[[ApplyContext, dict], Any]] = {
    "settle-out-entry": SettleOutEntry,
    "warm-light-leak": WarmLightLeak,
    "two-size-captions": TwoSizeCaptions,
    "card-list-page": CardListPage,
    "path-metaphor-page": PathMetaphorPage,
}
assert tuple(sorted(ADAPTERS)) == ADAPTER_NAMES, "recipe.ADAPTER_NAMES must list exactly the adapters"

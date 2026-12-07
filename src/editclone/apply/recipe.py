"""The one recipe interface the composer talks to (docs/contracts.md section 23).

A recipe joins the composer through one factory:

    make(ctx: ApplyContext, placement: dict) -> EffectRenderer

found in the effect record's ``recipe/apply.py`` or, for records written before this interface existed, in an
engine adapter (``editclone.apply.adapters``) that calls the recipe's own functions without changing them.

An EffectRenderer has:

    stage: str        "source" | "overlay" | "transform" | "transition"
    start_f: int      first output frame it touches (inclusive)
    end_f: int        first output frame after it (exclusive)
    prepare() -> None                         render whatever is rendered once (layers), cached under ctx.layer_dir()
    frame(f, picture) -> picture              picture: H x W x 3 uint8 RGB; return the new picture for output frame f

Optional visual-check interface: object_layer(f, name) returns an isolated H x W x 4 straight uint8 RGBA layer
in this stage's output coordinates, or None for unavailable evidence. A later source, transform or transition
can map it to its own output with transform_layer(f, rgba); omitting this hook invalidates the earlier sample.

Per output frame the composer starts from the recording frame and calls every active renderer, stage by stage in
the order of STAGES (and in plan order inside a stage). So captions (overlay) are burnt in before transforms and
move with the picture; transitions see the finished picture.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import numpy as np

from editclone import cache, paths, proc

STAGES = ("source", "overlay", "transform", "transition")
# Effects whose recipe predates recipe/apply.py and that the engine drives through an adapter calling recipe/build.py
# (editclone.apply.adapters.ADAPTERS has exactly these keys). Any other effect needs recipe/apply.py with make().
ADAPTER_NAMES = ("card-list-page", "path-metaphor-page", "settle-out-entry", "two-size-captions", "warm-light-leak")


class EffectRenderer(Protocol):
    stage: str
    start_f: int
    end_f: int

    def prepare(self) -> None: ...

    def frame(self, f: int, picture: np.ndarray) -> np.ndarray: ...


@dataclass
class ApplyContext:
    """What a recipe may know about the apply run. Everything is on the output timeline."""

    width: int
    height: int
    fps: int
    frames: int
    work_dir: Path
    words: list[dict] = field(default_factory=list)   # recording words on the output timeline (seconds)
    _hyperframes: Path | None = None
    _matte_run: Any = None

    @property
    def size(self) -> str:
        return f"{self.width}x{self.height}"

    def hyperframes(self) -> Path:
        """HyperFrames CLI script (EDITCLONE_HYPERFRAMES, else node_modules of the checkout)."""
        if self._hyperframes is None:
            override = paths.setting("HYPERFRAMES")
            candidates = [Path(override)] if override else []
            root = paths.repo_root()
            candidates.extend([
                root / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs",
                root.parent.parent / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs",
            ])
            found = next((item for item in candidates if item.is_file()), None)
            if found is None:
                raise proc.ToolMissing("HyperFrames CLI was not found in node_modules. / HyperFrames CLI node_modules içinde bulunamadı.")
            proc.tool("node")
            self._hyperframes = found
        return self._hyperframes

    def set_matte_run(self, run: Any) -> None:
        """Attach the one scene-level matte run prepared by the composer."""
        self._matte_run = run

    def matte_at(self, f: int) -> np.ndarray | None:
        """Soft person alpha for output frame *f*, or None for the plain-card fallback."""
        return None if self._matte_run is None else self._matte_run.matte_at(f)

    def layer_dir(self, effect: str, *key_parts: Any) -> tuple[Path, bool]:
        """Cache folder for rendered layers, keyed by content. Returns (folder, already_complete)."""
        folder = self.work_dir / "layers" / f"{effect}-{cache.key(effect, *key_parts)}"
        return folder, (folder / "done.json").is_file()

    @staticmethod
    def layer_done(folder: Path, info: dict | None = None) -> None:
        (folder / "done.json").write_text(json.dumps(info or {}, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    @staticmethod
    def fresh(folder: Path) -> Path:
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        return folder


def recipe_files_key(recipe_dir: Path) -> str:
    """Content key of a recipe folder (code and assets, not caches), so a changed recipe re-renders its layers."""
    parts = []
    for item in sorted(recipe_dir.rglob("*")):
        if item.is_file() and "__pycache__" not in item.parts:
            parts.append((item.relative_to(recipe_dir).as_posix(), cache.file_sha256(item)))
    return cache.key(parts)


_MODULES: dict[str, Any] = {}


def load_module(path: Path, tag: str) -> Any:
    """Import a recipe file under a private module name (several recipes may each have a build.py)."""
    key = f"editclone_recipe_{tag}_{cache.key(str(path.resolve()))}"
    if key in _MODULES:
        return _MODULES[key]
    # A recipe written on another computer may carry a default checkout path; the engine always points it at this one.
    os.environ.setdefault("EDITCLONE_REPO", paths.setting("REPO") or str(paths.repo_root()))
    os.environ.setdefault("EDITMETRY_REPO", os.environ["EDITCLONE_REPO"])   # recipes written under the first name
    spec = importlib.util.spec_from_file_location(key, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"cannot import recipe file: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    try:
        spec.loader.exec_module(module)
    except SystemExit as exc:
        raise ValueError(f"recipe file exited while loading: {path}: {exc}") from exc
    _MODULES[key] = module
    return module


def entry_point(record_dir: Path, effect: str) -> tuple[str | None, str | None]:
    """How the composer would load *effect*, decided without importing it: (entry, problem).

    entry is "recipe/apply.py" or "engine adapter"; problem explains why there is no entry. The library check and
    the composer both use this, so a record the check accepts is a record apply can run."""
    import ast

    recipe_dir = Path(record_dir) / "recipe"
    native = recipe_dir / "apply.py"
    if native.is_file():
        try:
            tree = ast.parse(native.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            return None, f"recipe/apply.py: cannot parse: {exc}"
        if not any(isinstance(node, ast.FunctionDef) and node.name == "make" for node in tree.body):
            return None, "recipe/apply.py: must define make(ctx, placement)"
        return "recipe/apply.py", None
    if effect in ADAPTER_NAMES and (recipe_dir / "build.py").is_file():
        return "engine adapter", None
    if (recipe_dir / "build.py").is_file() or (recipe_dir / "build.mjs").is_file():
        return None, ("recipe: no apply entry point: recipe/build.py is only driven through an engine adapter for "
                      f"{', '.join(ADAPTER_NAMES)}; add recipe/apply.py with make(ctx, placement)")
    return None, "recipe: no apply entry point: recipe/apply.py with make(ctx, placement) is required"


def factory(record_dir: Path, effect: str) -> tuple[Callable[[ApplyContext, dict], EffectRenderer], str]:
    """Return (make, entry) for an effect record: recipe/apply.py when present, else an engine adapter."""
    entry, problem = entry_point(record_dir, effect)
    if entry is None:
        raise ValueError(f"{effect}: {problem}")
    native = record_dir / "recipe" / "apply.py"
    if entry == "recipe/apply.py":
        module = load_module(native, "apply")
        make = getattr(module, "make", None)
        if not callable(make):
            raise ValueError(f"{effect}: recipe/apply.py must define make(ctx, placement)")
        return make, "recipe/apply.py"
    from editclone.apply.adapters import ADAPTERS

    return ADAPTERS[effect], "engine adapter"

"""The engine adapters call a recipe's own functions; here the recipes are small fakes with the same API."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from editmetry.apply.adapters import ADAPTERS, SettleOutEntry, WarmLightLeak
from editmetry.apply.recipe import ApplyContext, factory

FAKE_SETTLE = '''import json
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent


def merged_params(args):
    d = json.loads((HERE / "defaults.json").read_text(encoding="utf-8"))
    over = json.loads(Path(args.params).read_text(encoding="utf-8")) if args.params else {}
    direction = args.direction or over.get("direction") or d["direction"]
    p = {**d, **d["presets"][direction], **over, "direction": direction}
    p["size"] = [int(v) for v in args.size.split("x")]
    p["fps"] = args.fps
    c = p["curve"]
    p["bezier"] = list(c) if isinstance(c, list) else p["curves"][c]
    return p


def scale_at(p, t):
    return p["from_scale"] + (p["to_scale"] - p["from_scale"]) * min(1.0, t / p["duration_f"])


def zoom(img, s, centre):
    return np.full_like(img, int(round(s * 100)))


def render_frame(img, p, t):
    return zoom(img, scale_at(p, t), p["centre"])
'''

FAKE_LEAK = '''import json
from pathlib import Path
import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent


def merged_params(args):
    p = json.loads((HERE / "defaults.json").read_text(encoding="utf-8"))
    if args.params:
        p.update(json.loads(Path(args.params).read_text(encoding="utf-8")))
    p["size"] = [int(v) for v in args.size.split("x")]
    p["fps"] = args.fps
    if args.duration_f:
        p["duration_f"] = args.duration_f
    if args.cut_f is not None:
        p["cut_f"] = args.cut_f
    return p


def render_layer(p, hf, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    w, h = p["size"]
    for i in range(p["duration_f"]):
        Image.new("RGBA", (w, h), (255, 255, 255, 255 if i == p["cut_f"] else 0)).save(out_dir / f"frame_{i + 1:06d}.png")
    return sorted(out_dir.glob("frame_*.png"))


def transform_at(keys, u, prop):
    ks = [k for k in keys if prop in k]
    return float(ks[0][prop]) if ks else 0.0
'''


def _record(root: Path, name: str, build: str, defaults: dict, transform: dict | None = None) -> Path:
    record = root / "effects" / name
    (record / "recipe").mkdir(parents=True)
    (record / "recipe" / "build.py").write_text(build, encoding="utf-8")
    (record / "recipe" / "defaults.json").write_text(json.dumps(defaults), encoding="utf-8")
    if transform is not None:
        (record / "recipe" / "transform.json").write_text(json.dumps(transform), encoding="utf-8")
    return record


def _ctx(tmp_path: Path) -> ApplyContext:
    ctx = ApplyContext(width=32, height=48, fps=30, frames=100, work_dir=tmp_path / "work")
    ctx._hyperframes = tmp_path / "hyperframes.mjs"  # never run: the fake recipe draws its own layer
    return ctx


def test_known_records_get_engine_adapters(tmp_path: Path):
    assert sorted(ADAPTERS) == ["card-list-page", "path-metaphor-page", "settle-out-entry", "two-size-captions", "warm-light-leak"]
    record = _record(tmp_path, "settle-out-entry", FAKE_SETTLE, {})
    make, entry = factory(record, "settle-out-entry")
    assert make is SettleOutEntry and entry == "engine adapter"


def test_settle_adapter_runs_the_curve_then_holds_until(tmp_path: Path):
    defaults = {"direction": "out", "duration_f": 10, "curve": "settle", "curves": {"settle": [0, 0.5, 0.5, 1]},
                "centre": [0.5, 0.5], "presets": {"out": {"from_scale": 1.3, "to_scale": 1.0}, "in": {"from_scale": 1.0, "to_scale": 1.1}}}
    record = _record(tmp_path, "settle-out-entry", FAKE_SETTLE, defaults)
    ctx = _ctx(tmp_path)
    placement = {"id": "push", "effect": "settle-out-entry", "at_f": 20, "until_f": 50, "params": {"direction": "in", "curve": [0, 0, 1, 1]},
                 "set": {}, "options": {}, "record_dir": record}
    renderer = SettleOutEntry(ctx, placement)
    assert (renderer.stage, renderer.start_f, renderer.end_f) == ("transform", 20, 50)
    assert renderer.p["bezier"] == [0, 0, 1, 1] and renderer.p["to_scale"] == 1.1
    picture = np.zeros((48, 32, 3), np.uint8)
    assert renderer.frame(25, picture)[0, 0, 0] == 105      # half way: 1.05
    assert renderer.frame(45, picture)[0, 0, 0] == 110      # held at the end scale until until_f
    placement.update(id="settle", at_f=0, until_f=None, params={"direction": "out"})
    assert (SettleOutEntry(ctx, placement).start_f, SettleOutEntry(ctx, placement).end_f) == (0, 10)


def test_leak_adapter_centres_on_the_cut_and_screen_blends(tmp_path: Path):
    defaults = {"duration_f": 7, "cut_f": 2}
    transform = {"before": [{"u": 0.0, "scale": 1.0}], "after": [{"u": 0.0, "scale": 1.1}]}
    record = _record(tmp_path, "warm-light-leak", FAKE_LEAK, defaults, transform)
    ctx = _ctx(tmp_path)
    placement = {"id": "leak", "effect": "warm-light-leak", "at_f": 30, "until_f": None, "params": {}, "set": {},
                 "options": {"flat_after_scale": True}, "record_dir": record}
    renderer = WarmLightLeak(ctx, placement)
    assert (renderer.stage, renderer.start_f, renderer.end_f) == ("transition", 28, 35)
    assert all(key.get("scale") == 1.0 for key in renderer.tracks["after"])
    renderer.prepare()
    picture = np.full((48, 32, 3), 40, np.uint8)
    assert renderer.frame(30, picture).min() == 255        # the layer is white on the cut frame: screen gives white
    assert renderer.frame(31, picture).max() == 40         # transparent elsewhere: picture unchanged
    cached = list((ctx.work_dir / "layers").iterdir())
    assert len(cached) == 1 and (cached[0] / "done.json").is_file()
    again = WarmLightLeak(ctx, dict(placement, id="leak2", at_f=60))
    again.prepare()                                         # same parameters: the cached layer is reused
    assert list((ctx.work_dir / "layers").iterdir()) == cached


def test_adapter_reports_a_changed_recipe(tmp_path: Path):
    record = _record(tmp_path, "warm-light-leak", "def merged_params(args):\n    return {}\n", {})
    with pytest.raises(ValueError, match="no longer provides render_layer, transform_at"):
        WarmLightLeak(_ctx(tmp_path), {"id": "x", "effect": "warm-light-leak", "at_f": 5, "params": {}, "record_dir": record})


def test_native_recipe_wins_over_the_adapter(tmp_path: Path):
    record = _record(tmp_path, "warm-light-leak", FAKE_LEAK, {"duration_f": 7, "cut_f": 2})
    (record / "recipe" / "apply.py").write_text("def make(ctx, placement):\n    return None\n", encoding="utf-8")
    _make, entry = factory(record, "warm-light-leak")
    assert entry == "recipe/apply.py"

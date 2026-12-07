from __future__ import annotations

import hashlib
import json
from pathlib import Path

from editclone import schema
from editclone.apply.recipe import ApplyContext, factory


ROOT = Path(__file__).resolve().parents[2]
EFFECTS = ROOT / "library" / "effects"
GRAPHICS = ("rotating-grid", "phone-focus", "glow-steps")


def test_graphic_effect_records_and_hyperframes_contract():
    for name in GRAPHICS:
        record = EFFECTS / name
        effect = json.loads((record / "effect.json").read_text(encoding="utf-8"))
        assert schema.errors(effect, "effect") == []
        entry, problem = __import__("editclone.apply.recipe", fromlist=["entry_point"]).entry_point(record, name)
        assert (entry, problem) == ("recipe/apply.py", None)
        html = (record / "recipe" / "index.html").read_text(encoding="utf-8")
        scene = (record / "recipe" / "scene.js").read_text(encoding="utf-8")
        assert "data-no-timeline" in html and "data-duration" in html
        assert 'data-composition-id="main"' in html   # HyperFrames reports zero duration without a composition root
        assert "hf-seek" in scene
        assert all(token not in scene for token in ("requestAnimationFrame", "setTimeout", "setInterval", "Math.random"))


def test_recipe_project_is_byte_deterministic_and_parameters_drive_geometry(tmp_path: Path):
    ctx = ApplyContext(width=216, height=384, fps=30, frames=90, work_dir=tmp_path / "work")
    placement = {"id": "steps", "effect": "glow-steps", "at_f": 5, "until_f": 65,
                 "params": {"steps": ["ONE", "TWO", "THREE"], "color": "#00ffaa"}, "set": {},
                 "record_dir": EFFECTS / "glow-steps"}
    make, _entry = factory(placement["record_dir"], placement["effect"])
    a = make(ctx, placement)
    b = make(ctx, placement)
    assert (a.stage, a.start_f, a.end_f) == ("overlay", 5, 65)
    assert a.params["steps"] == ["ONE", "TWO", "THREE"] and a.params["duration_f"] == 60
    assert a.params["start_f"] == 5   # word-timed rungs (step_s, output seconds) are placed relative to this
    one, two = a._project(tmp_path / "a"), b._project(tmp_path / "b")
    digest = lambda folder: hashlib.sha256(b"".join((folder / name).read_bytes() for name in ("index.html", "params.js", "scene.js"))).hexdigest()
    assert digest(one) == digest(two)

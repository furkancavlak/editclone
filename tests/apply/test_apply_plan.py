from __future__ import annotations

import json
from pathlib import Path

import pytest

from editmetry import schema
from editmetry.apply import plan as P
from editmetry.apply.compose import build
from editmetry.paths import schemas_dir

from apply_helpers import make_library, make_words, plan_doc, write_plan


def tm() -> P.TimeMap:
    return P.TimeMap([{"raw_start_s": 0.0, "raw_end_s": 1.6}, {"raw_start_s": 2.0, "raw_end_s": 3.2}], 30)


def test_time_map_tiles_output_and_samples_and_holds():
    t = tm()
    assert t.frames == 84
    assert t.to_json() == [{"raw_start_s": 0.0, "raw_end_s": 1.6, "out_start_f": 0, "out_end_f": 48},
                           {"raw_start_s": 2.0, "raw_end_s": 3.2, "out_start_f": 48, "out_end_f": 84}]
    # 25 fps recording on a 30 fps timeline: the frame on screen at that instant, never a blend
    assert [t.raw_frame(f, 25) for f in (0, 1, 5, 6, 10, 47, 48, 83)] == [0, 0, 4, 5, 8, 39, 50, 79]
    assert t.out_time(1.7) is None
    assert t.out_time(2.5) == pytest.approx(2.1)


def test_time_map_rejects_reorder_and_overlap():
    with pytest.raises(ValueError, match="recording order"):
        P.TimeMap([{"raw_start_s": 2.0, "raw_end_s": 3.0}, {"raw_start_s": 0.0, "raw_end_s": 1.0}], 30)
    with pytest.raises(ValueError, match="exceeds"):
        P.TimeMap([{"raw_start_s": 0.0, "raw_end_s": 1.0}], 30, frames=31)


def test_words_move_onto_the_output_and_cut_words_drop():
    words = [{"i": 0, "text": "one", "start_s": 0.5, "end_s": 0.8},
             {"i": 1, "text": "gone", "start_s": 1.7, "end_s": 1.9},
             {"i": 2, "text": "half", "start_s": 1.5, "end_s": 1.8},
             {"i": 3, "text": "three", "start_s": 2.5, "end_s": 2.9}]
    out = P.words_on_output(words, tm())
    assert [w["i"] for w in out] == [0, 2, 3]
    assert out[1] == {"i": 2, "text": "half", "start_s": 1.5, "end_s": 1.6}
    assert out[2]["start_s"] == pytest.approx(2.1) and out[2]["end_s"] == pytest.approx(2.5)


def test_a_word_whose_start_was_cut_is_anchored_where_it_is_heard():
    """the caption keeps a word whose first instants were cut (ASR starts often come early); its anchor agrees"""
    words = [{"i": 0, "text": "half", "start_s": 1.5, "end_s": 1.8}]
    assert P.words_on_output(words, tm())[0]["start_s"] == 1.5
    assert P.word_frame({"w": 0}, words, tm(), "x") == 45
    late = [{"i": 0, "text": "late", "start_s": 1.95, "end_s": 2.3}]   # starts in the removed 1.6-2.0 s, ends kept
    assert P.word_frame({"w": 0}, late, tm(), "x") == 48
    assert P.resolve_refs({"$word": 0}, late, tm(), "p") == pytest.approx(1.6)


def test_word_anchor_resolves_and_refuses_cut_material():
    words = [{"i": 0, "text": "one", "start_s": 0.5, "end_s": 0.8}, {"i": 1, "text": "gone", "start_s": 1.7, "end_s": 1.9},
             {"i": 2, "text": "three,", "start_s": 2.5, "end_s": 2.9}]
    assert P.word_frame({"w": 2, "text": "Three"}, words, tm(), "x") == 63
    assert P.word_frame({"w": 2, "edge": "end", "offset_f": -2}, words, tm(), "x") == 73
    with pytest.raises(ValueError, match="cut away"):
        P.word_frame({"w": 1}, words, tm(), "x")
    with pytest.raises(ValueError, match="does not match"):
        P.word_frame({"w": 0, "text": "two"}, words, tm(), "x")
    params = P.resolve_refs({"items": [{"lead_s": {"$word": 2}}, {"end": {"$word": 0, "edge": "end"}}]}, words, tm(), "p")
    assert params == {"items": [{"lead_s": 2.1}, {"end": 0.8}]}


def test_set_paths_and_deep_merge():
    target = {"phrases": [{"at_s": 1.0, "words": []}], "camera": {"punch": {"scale": 1.7}}}
    P.apply_set(target, {"phrases.0.at_s": 4.5, "camera.punch.at_s": 6.0, "new.key": 1})
    assert target == {"phrases": [{"at_s": 4.5, "words": []}], "camera": {"punch": {"scale": 1.7, "at_s": 6.0}}, "new": {"key": 1}}
    with pytest.raises(ValueError, match="list index"):
        P.apply_set(target, {"phrases.3.at_s": 1})
    assert P.deep_merge({"a": {"b": 1, "c": 2}}, {"a": {"c": 3}}) == {"a": {"b": 1, "c": 3}}


def test_overrides_match_effect_and_applies_to():
    doc = {"overrides": [{"effect": "zoom", "params": {"curve": [0, 0, 1, 1]}, "applies_to": ["in"]},
                         {"effect": "zoom", "params": {"scale": 2}}, {"effect": "leak", "params": {}}]}
    push = {"id": "p1", "effect": "zoom", "params": {"direction": "in"}}
    settle = {"id": "p2", "effect": "zoom", "params": {"direction": "out"}}
    assert len(P.overrides_for(doc, push)) == 2
    assert P.overrides_for(doc, settle) == [doc["overrides"][1]]


def test_schema_examples_and_cross_field_rules():
    example = json.loads((schemas_dir() / "examples" / "apply-plan.valid.json").read_text(encoding="utf-8"))
    assert schema.errors(example, "apply-plan") == []
    invalid = json.loads((schemas_dir() / "examples" / "apply-plan.invalid.at.json").read_text(encoding="utf-8"))
    assert any(line.startswith("placements[0]") for line in schema.errors(invalid, "apply-plan"))
    example["keep"].reverse()
    example["placements"][1]["id"] = "p01"
    found = schema.errors(example, "apply-plan")
    assert "keep[1].raw_start_s: kept ranges must be in recording order without overlap" in found
    assert "placements[1].id: must be unique" in found


def test_build_resolves_placements_overrides_and_refuses_overlap(tmp_path: Path):
    library = make_library(tmp_path)
    words = make_words(tmp_path / "words.json")
    editor = library / "editors" / "test-editor"
    editor.mkdir(parents=True)
    (editor / "overrides.json").write_text(json.dumps({"schema": "editmetry.overrides/v1", "editor": "test-editor",
        "overrides": [{"effect": "box-overlay", "params": {"color": [255, 0, 0]}, "reason": "owner likes red"}]}), encoding="utf-8")
    placements = [{"id": "box", "effect": "box-overlay", "at_f": 0, "params": {"size": 10}},
                  {"id": "zoom", "effect": "zoom-two", "at_word": {"w": 2, "text": "three"}, "params": {}}]
    plan = write_plan(tmp_path / "plan.json", plan_doc(tmp_path / "rec.mp4", words, library, placements, editor="test-editor"))
    _plan, t, placed, ctx = build(plan, tmp_path / "out")
    assert t.frames == 84 and ctx.frames == 84
    by_id = {p["id"]: (p, r, entry) for p, r, entry in placed}
    assert by_id["box"][0]["params"] == {"size": 10, "color": [255, 0, 0]}
    assert by_id["box"][0]["overrides"] == ["owner likes red"]
    assert (by_id["zoom"][1].start_f, by_id["zoom"][1].end_f) == (63, 84)
    assert by_id["zoom"][2] == "recipe/apply.py"
    assert [w["i"] for w in ctx.words] == [0, 2]

    overlap = placements + [{"id": "zoom2", "effect": "zoom-two", "at_f": 70, "params": {}}]
    write_plan(plan, plan_doc(tmp_path / "rec.mp4", words, library, overlap))
    with pytest.raises(ValueError, match="two transform effects overlap"):
        build(plan, tmp_path / "out")

    cut = [{"id": "zoom", "effect": "zoom-two", "at_word": {"w": 1}, "params": {}}]
    write_plan(plan, plan_doc(tmp_path / "rec.mp4", words, library, cut))
    with pytest.raises(ValueError, match="cut away"):
        build(plan, tmp_path / "out")


def test_build_refuses_drafts_and_clip_only_effects(tmp_path: Path):
    library = make_library(tmp_path)
    words = make_words(tmp_path / "words.json")
    effect_path = library / "effects" / "box-overlay" / "effect.json"
    effect = json.loads(effect_path.read_text(encoding="utf-8"))
    effect["status"] = "draft"
    effect_path.write_text(json.dumps(effect), encoding="utf-8")
    placements = [{"id": "box", "effect": "box-overlay", "at_f": 0, "params": {}}]
    plan = write_plan(tmp_path / "plan.json", plan_doc(tmp_path / "rec.mp4", words, library, placements))
    with pytest.raises(ValueError, match="draft"):
        build(plan, tmp_path / "out")
    write_plan(plan, plan_doc(tmp_path / "rec.mp4", words, library, placements, allow={"draft": True}))
    assert len(build(plan, tmp_path / "out")[2]) == 1
    effect["status"], effect["generalization"]["verdict"] = "accepted", "this_clip_only"
    effect_path.write_text(json.dumps(effect), encoding="utf-8")
    write_plan(plan, plan_doc(tmp_path / "rec.mp4", words, library, placements))
    with pytest.raises(ValueError, match="only on the clip"):
        build(plan, tmp_path / "out")


def test_unknown_effect_without_entry_point(tmp_path: Path):
    library = make_library(tmp_path)
    (library / "effects" / "box-overlay" / "recipe" / "apply.py").unlink()
    words = make_words(tmp_path / "words.json")
    plan = write_plan(tmp_path / "plan.json", plan_doc(tmp_path / "rec.mp4", words, library,
                                                       [{"id": "box", "effect": "box-overlay", "at_f": 0, "params": {}}]))
    with pytest.raises(ValueError, match="no apply entry point"):
        build(plan, tmp_path / "out")

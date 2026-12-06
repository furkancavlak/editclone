from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from editclone import schema
from editclone.paths import schemas_dir


EXAMPLES = schemas_dir() / "examples"
GATE_IDS = [
    "file_integrity",
    "black_or_frozen",
    "plan_coverage",
    "audio_levels",
    "caption_timing",
    "safe_area",
    "face_overlap",
    "av_sync",
]
METRIC_IDS = [
    "cuts_per_10s",
    "shot_len_median",
    "zooms_per_10s",
    "zoom_scale_median",
    "caption_words_per_group",
    "caption_coverage",
    "sfx_per_10s",
    "speech_gap_p90",
]
WARNING_CODES = [
    "no_speech",
    "music_over_speech",
    "variable_frame_rate",
    "low_resolution",
    "landscape",
    "short_video",
    "no_audio",
]
ACTION_TYPES = [
    "caption_chunks",
    "punch_in",
    "hook_marker",
    "music_duck",
    "sfx_hit",
    "slow_push",
    "caption_active_word",
    "title_card",
    "j_cut",
    "l_cut",
    "progress_bar",
    "counter",
    "word_pop",
    "pointer_marks",
    "pip_split",
    "face_crop",
    "broll_user",
    "lower_third",
    "payoff_loop",
    "color_match",
    "magnifier",
    "device_frame",
    "speed_ramp_freeze",
    "flash_transition",
    "speech_clean",
    "text_behind",
    "parallax_25d",
    "chart_anim",
]


def read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def valid_example(name: str) -> dict:
    return read_json(EXAMPLES / f"{name}.valid.json")


@pytest.mark.parametrize("name", schema.NAMES)
def test_schema_is_valid_draft_2020_12(name: str):
    document = schema.load(name)
    assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(document)


@pytest.mark.parametrize("name", schema.NAMES)
def test_valid_example_passes(name: str):
    assert schema.errors(valid_example(name), name) == []


INVALID_PATHS = {
    "measure.invalid.confidence.json": "shots[0].conf",
    "measure.invalid.source-extra.json": "source",
    "measure.invalid.warning-code.json": "warnings[0].code",
    "words.invalid.extra.json": "$",
    "words.invalid.index-gap.json": "words[1].i",
    "words.invalid.probability.json": "words[0].prob",
    "style-card.invalid.case.json": "captions.case.value",
    "style-card.invalid.extra.json": "$",
    "style-card.invalid.ratio.json": "captions.coverage.value",
    "edit-plan.invalid.anchor-offset.json": "segments[0].from.offset_f",
    "edit-plan.invalid.cut-action.json": "events[0].action.type",
    "edit-plan.invalid.raw-seconds.json": "events[0].at",
    "quality-report.invalid.fix-rounds.json": "fix_rounds",
    "quality-report.invalid.gate-status.json": "gates[0].status",
    "quality-report.invalid.metric-id.json": "metrics[0].id",
    "element.invalid.extra.json": "$",
    "element.invalid.id.json": "id",
    "element.invalid.renderer.json": "renderer",
    "fixture-truth.invalid.box-norm.json": "text[0].box_norm[0]",
    "fixture-truth.invalid.fps.json": "fps",
    "fixture-truth.invalid.variant.json": "variant",
}


@pytest.mark.parametrize("filename, expected_path", INVALID_PATHS.items())
def test_invalid_example_fails_at_planted_path(filename: str, expected_path: str):
    name = filename.split(".invalid.", 1)[0]
    found = schema.errors(read_json(EXAMPLES / filename), name)
    assert found
    assert any(expected_path in line for line in found), found


def set_path(obj: dict, path: tuple[object, ...], value: object) -> None:
    target = obj
    for part in path[:-1]:
        target = target[part]  # type: ignore[index,assignment]
    target[path[-1]] = value  # type: ignore[index]


MEASURE_RULES = [
    (("shots", 0, "start_f"), 1, "shots[0].start_f"),
    (("shots", 1, "start_f"), 301, "shots[1].start_f"),
    (("shots", 1, "end_f"), 599, "shots[-1].end_f"),
    (("motion", 0, "shot"), 3, "motion[0].shot"),
    (("motion", 0, "end_f"), 601, "motion[0]"),
    (("motion", 0, "end_f"), 346, "at most 15 frames"),
    (("text", 0, "end_f"), 15, "text[0].end_f"),
    (("speech", "silences", 0, "end_s"), 2.4, "at least 0.15 seconds"),
]


@pytest.mark.parametrize("path, value, expected", MEASURE_RULES)
def test_measure_cross_field_rules(path: tuple[object, ...], value: object, expected: str):
    obj = valid_example("measure")
    set_path(obj, path, value)
    assert any(expected in line for line in schema.errors(obj, "measure"))


WORDS_RULES = [
    (("words", 1, "i"), 3, "words[1].i"),
    (("words", 0, "end_s"), 0.5, "words[0].end_s"),
    (("words", 1, "start_s"), 1.0, "words[1].start_s"),
]


@pytest.mark.parametrize("path, value, expected", WORDS_RULES)
def test_words_cross_field_rules(path: tuple[object, ...], value: object, expected: str):
    obj = valid_example("words")
    set_path(obj, path, value)
    assert any(expected in line for line in schema.errors(obj, "words"))


def test_measure_pan_requires_unit_scale():
    obj = valid_example("measure")
    obj["motion"][0].update({"kind": "pan", "scale_to": 1.12})
    assert any("motion[0].scale_to" in line for line in schema.errors(obj, "measure"))


def test_edit_plan_non_instant_event_requires_until():
    obj = valid_example("edit-plan")
    del obj["events"][0]["until"]
    assert any("events[0]" in line and "until" in line for line in schema.errors(obj, "edit-plan"))


@pytest.mark.parametrize(
    "field, value",
    [("unit", "percent"), ("tolerance", 0.39)],
)
def test_quality_metric_definition_is_checked(field: str, value: object):
    obj = valid_example("quality-report")
    metric = next(item for item in obj["metrics"] if item["id"] == "caption_words_per_group")
    metric[field] = value
    assert any("metrics[4]" in line for line in schema.errors(obj, "quality-report"))


def test_quality_gate_ids_appear_exactly_once():
    obj = valid_example("quality-report")
    obj["gates"][1]["id"] = obj["gates"][0]["id"]
    assert any("gates" in line and "exactly once" in line for line in schema.errors(obj, "quality-report"))


def test_quality_metric_ids_appear_exactly_once():
    obj = valid_example("quality-report")
    obj["metrics"][1]["id"] = obj["metrics"][0]["id"]
    assert any("metrics" in line and "exactly once" in line for line in schema.errors(obj, "quality-report"))


@pytest.mark.parametrize(
    "field, value",
    [("in_range_count", 8), ("metric_count", 7)],
)
def test_quality_counts_match_metrics(field: str, value: int):
    obj = valid_example("quality-report")
    obj[field] = value
    assert any(line.startswith(f"{field}:") for line in schema.errors(obj, "quality-report"))


@pytest.mark.parametrize("field", ["segments", "events"])
def test_edit_plan_ids_are_unique(field: str):
    obj = valid_example("edit-plan")
    duplicate = copy.deepcopy(obj[field][0])
    duplicate_index = len(obj[field])
    obj[field].append(duplicate)
    assert any(
        line.startswith(f"{field}[{duplicate_index}].id:")
        for line in schema.errors(obj, "edit-plan")
    )


def test_contract_enums_match_exactly():
    measure = schema.load("measure")
    report = schema.load("quality-report")
    plan = schema.load("edit-plan")
    assert measure["properties"]["warnings"]["items"]["properties"]["code"]["enum"] == WARNING_CODES
    assert report["properties"]["gates"]["items"]["properties"]["id"]["enum"] == GATE_IDS
    assert report["properties"]["metrics"]["items"]["properties"]["id"]["enum"] == METRIC_IDS
    assert plan["properties"]["events"]["items"]["properties"]["action"]["properties"]["type"]["enum"] == ACTION_TYPES


def test_errors_are_deterministic():
    obj = read_json(EXAMPLES / "quality-report.invalid.metric-id.json")
    assert schema.errors(obj, "quality-report") == schema.errors(obj, "quality-report")


def test_load_rejects_unknown_name():
    with pytest.raises(ValueError, match="unknown schema"):
        schema.load("not-a-schema")


def test_check_raises_first_ten_lines():
    obj = valid_example("quality-report")
    obj["gates"] = []
    with pytest.raises(ValueError) as caught:
        schema.check(obj, "quality-report")
    assert 1 <= len(str(caught.value).splitlines()) <= 10

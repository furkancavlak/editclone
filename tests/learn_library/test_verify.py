from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from editmetry import schema
from editmetry.learn.verify import main, verify
from editmetry.paths import schemas_dir

from learn_library_helpers import event, example, make_work, write_json


INVALID_EXAMPLES = [
    ("observations.invalid.confidence.json", "events[0].confidence"),
    ("observations.invalid.evidence.json", "events[0].evidence_f"),
    ("observations.invalid.extra.json", "$"),
    ("learned-timeline.invalid.id-gap.json", "events[0].id"),
    ("learned-timeline.invalid.crosscheck.json", "crosscheck.cut.matched"),
    ("learned-timeline.invalid.extra.json", "$"),
    ("rules.invalid.signal.json", "rules[0].when[0].signal"),
    ("rules.invalid.status.json", "rules[0].support.videos"),
    ("rules.invalid.support.json", "rules[0].support.times"),
    ("editor.invalid.frames-seen.json", "sources[0].frames_seen"),
    ("editor.invalid.name.json", "name"),
    ("editor.invalid.extra.json", "$"),
    ("effect.invalid.defaults.json", "defaults"),
    ("effect.invalid.general.json", "generalization.tests"),
    ("effect.invalid.class-status.json", "status"),
]


@pytest.mark.parametrize("filename, expected_path", INVALID_EXAMPLES)
def test_new_invalid_examples_fail_for_intended_reason(filename: str, expected_path: str):
    path = schemas_dir() / "examples" / filename
    obj = json.loads(path.read_text(encoding="utf-8"))
    name = filename.split(".invalid.", 1)[0]
    problems = schema.errors(obj, name)
    assert problems
    assert any(expected_path in problem for problem in problems), problems


def _write_observation(work: Path, value: dict) -> Path:
    path = work / "observations" / "c01.json"
    path.write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")
    return path


def test_valid_observation_passes_with_prepare(tmp_path: Path):
    work, _prepare, _observation = make_work(tmp_path)
    assert verify(work / "observations" / "c01.json", work) == []


OBSERVATION_RULES = [
    ("chunk", lambda obj: obj.update(chunk="c02"), "chunk: 'c02' does not exist in prepare.json"),
    ("range", lambda obj: obj.update(start_f=1), "start_f: must equal the chunk start_f in prepare.json"),
    ("event_inside", lambda obj: obj["events"][0].update(start_f=599, end_f=601), "events[0]: range must lie inside the chunk range"),
    ("end_after_start", lambda obj: obj["events"][0].update(end_f=40), "events[0].end_f: must be greater than start_f"),
    ("unique_ids", lambda obj: obj["events"].append(copy.deepcopy(obj["events"][0])), "events[1].id: must be unique"),
    ("evidence_inside", lambda obj: obj["events"][0].update(evidence_f=[40, 600]), "events[0].evidence_f[1]: frame must lie inside the chunk range"),
    ("evidence_near", lambda obj: obj["events"][0].update(evidence_f=[1, 2]), "events[0].evidence_f: at least one frame must be within 2 frames of the event range"),
    ("cut_evidence", lambda obj: obj["events"].__setitem__(0, {**event(kind="cut", start_f=40, end_f=41), "evidence_f": [40, 41]}), "events[0].evidence_f: a cut at frame 40 requires frames 39 and 40"),
    ("word_exists", lambda obj: obj["events"][0].update(tied_to={"type": "word", "w": 99}), "events[0].tied_to.w: word index 99 does not exist"),
]


@pytest.mark.parametrize("_name, mutate, expected", OBSERVATION_RULES)
def test_observation_semantic_rules(tmp_path: Path, _name: str, mutate, expected: str):
    work, _prepare, observation = make_work(tmp_path)
    mutate(observation)
    path = _write_observation(work, observation)
    assert expected in verify(path, work)


def test_observation_requires_two_different_evidence_frames():
    obj = example("observations")
    obj["events"][0]["evidence_f"] = [45, 45]
    assert any(line.startswith("events[0].evidence_f:") for line in schema.errors(obj, "observations"))


def test_observation_confidence_is_bounded():
    obj = example("observations")
    obj["events"][0]["confidence"] = 1.1
    assert any(line.startswith("events[0].confidence:") for line in schema.errors(obj, "observations"))


RULE_RULES = [
    (lambda rule: rule.update(status="rule"), "rules[0].support.videos: rule needs at least 2 videos"),
    (lambda rule: (rule.update(status="candidate"), rule["support"].update(times=1)), "rules[0].support.times: candidate needs at least 2 times"),
    (lambda rule: (rule.update(status="rule"), rule["support"].update(times=1, videos=2)), "rules[0].status: support.times 1 must be observation"),
    (lambda rule: rule["support"].update(times=4, opportunities=3), "rules[0].support.times: must not exceed opportunities"),
    (lambda rule: rule["does"].update(element="missing_element"), "rules[0].does.element: unknown element 'missing_element'"),
]


@pytest.mark.parametrize("mutate, expected", RULE_RULES)
def test_rules_semantic_rules(mutate, expected: str):
    obj = example("rules")
    mutate(obj["rules"][0])
    assert expected in schema.errors(obj, "rules")


def test_rules_require_nothing_otherwise():
    obj = example("rules")
    obj["rules"][0]["otherwise"] = "repeat"
    assert any(line.startswith("rules[0].otherwise:") for line in schema.errors(obj, "rules"))


def test_rules_signals_use_fixed_list():
    obj = example("rules")
    obj["rules"][0]["when"][0]["signal"] = "magic"
    assert any(line.startswith("rules[0].when[0].signal:") for line in schema.errors(obj, "rules"))


def test_rule_ids_are_unique():
    obj = example("rules")
    obj["rules"].append(copy.deepcopy(obj["rules"][0]))
    assert "rules[1].id: must be unique" in schema.errors(obj, "rules")


def test_verify_cli_missing_input_is_usage_error(tmp_path: Path, capsys):
    args = type("Args", (), {"path": str(tmp_path / "missing.json"), "prepare": None})()
    assert main(args) == 2
    assert "input does not exist" in capsys.readouterr().err


def test_verify_recognises_schema_key(tmp_path: Path):
    path = tmp_path / "rules.json"
    write_json(path, example("rules"), "rules")
    assert verify(path) == []

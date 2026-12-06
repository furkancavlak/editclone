from __future__ import annotations

import argparse
import json
import shutil
from copy import deepcopy
from pathlib import Path

import pytest

from editmetry.plan import anchors
from editmetry.plan.auto import auto_plan, main as auto_main
from editmetry.plan.compile import compile
from editmetry.plan.validate import main as validate_main
from editmetry.plan.validate import validate
from editmetry.schema import errors as schema_errors

from plan_helpers import fixture_documents


def test_anchors_resolve_offsets_errors_and_turkish_case() -> None:
    words = [
        {"i": 0, "text": "İSTANBUL!", "start_s": 1.0, "end_s": 1.4, "prob": 1.0},
        {"i": 1, "text": "IŞIK.", "start_s": 1.5, "end_s": 1.9, "prob": 1.0},
    ]
    assert anchors.resolve({"w": 0, "edge": "start", "text": "istanbul"}, words) == 1.0
    assert anchors.resolve({"w": 1, "edge": "end", "text": "ışık", "offset_f": 3}, words) == 2.0
    assert anchors.make(words, 0, "start") == {"w": 0, "edge": "start", "text": "İSTANBUL!"}
    with pytest.raises(ValueError, match="out of range"):
        anchors.resolve({"w": 2, "edge": "start", "text": "x"}, words)
    with pytest.raises(ValueError, match="does not match"):
        anchors.resolve({"w": 0, "edge": "start", "text": "ankara"}, words)


def _good() -> tuple[dict, list[dict], dict, dict]:
    measure, words, card = fixture_documents()
    plan = auto_plan(measure, words, card)
    return plan, words, measure, card


def test_good_plan_validates_and_compile_invariants() -> None:
    plan, words, measure, _card = _good()
    assert validate(plan, words) == []
    timeline = compile(plan, words, measure["source"])
    assert schema_errors(timeline, "timeline") == []
    assert timeline["segments"][0]["out_start_f"] == 0
    assert timeline["segments"][-1]["out_end_f"] == timeline["output"]["frames"]
    assert all(
        left["out_end_f"] == right["out_start_f"]
        for left, right in zip(timeline["segments"], timeline["segments"][1:])
    )
    expected = sum(round((item["raw_end_s"] - item["raw_start_s"]) * 30) for item in timeline["segments"])
    assert abs(timeline["output"]["frames"] - expected) <= len(timeline["segments"])

    cuts = [item["raw_start_s"] for item in timeline["segments"]] + [item["raw_end_s"] for item in timeline["segments"]]
    assert not any(word["start_s"] < cut < word["end_s"] for cut in cuts for word in words)
    captions = timeline["captions"]
    assert captions
    assert all(item["out_end_f"] - item["out_start_f"] >= 8 for item in captions)
    assert all(left["out_end_f"] <= right["out_start_f"] for left, right in zip(captions, captions[1:]))
    segment_cuts = {item["out_end_f"] for item in timeline["segments"][:-1]}
    assert not any(item["out_start_f"] < cut < item["out_end_f"] for item in captions for cut in segment_cuts)
    for item in captions:
        assert item["style"]["active_word"] is True
        assert all(item["out_start_f"] <= word["out_start_f"] < word["out_end_f"] <= item["out_end_f"] for word in item["words"])
        assert all(left["out_end_f"] == right["out_start_f"] for left, right in zip(item["words"], item["words"][1:]))


def test_validate_rejection_matrix() -> None:
    plan, words, _measure, _card = _good()

    bad = deepcopy(plan)
    bad["segments"][0]["from"] = 0.5
    assert any("segments[0].from" in item for item in validate(bad, words))

    bad = deepcopy(plan)
    bad["segments"][0]["from"]["text"] = "wrong"
    assert any("segments[0].from" in item and "match" in item for item in validate(bad, words))

    bad = deepcopy(plan)
    bad["segments"][1]["from"] = deepcopy(bad["segments"][0]["from"])
    assert any("segments[1].from" in item and "overlap" in item for item in validate(bad, words))

    bad = deepcopy(plan)
    bad["segments"][0]["to"]["offset_f"] = -1
    assert any("segments[0].to" in item and "inside" in item for item in validate(bad, words))

    bad = deepcopy(plan)
    removed_word = plan["segments"][0]["to"]["w"]
    bad["segments"][0]["to"] = anchors.make(words, removed_word - 1, "end")
    bad["events"][0]["at"] = anchors.make(words, removed_word, "start")
    assert any("events[0].at" in item and "removed" in item for item in validate(bad, words))

    bad = deepcopy(plan)
    bad["events"][0]["action"]["type"] = "not_an_element"
    assert any("events[0].action.type" in item for item in validate(bad, words))

    bad = deepcopy(plan)
    bad["events"][0]["action"]["scale"] = 2.0
    assert any("events[0].action" in item and "2.0" in item for item in validate(bad, words))

    bad = deepcopy(plan)
    duplicate = deepcopy(bad["events"][0])
    duplicate["id"] = "overlap"
    bad["events"].append(duplicate)
    assert any("main event" in item for item in validate(bad, words))

    bad = deepcopy(plan)
    zoom = deepcopy(bad["events"][0])
    zoom["id"] = "z2"
    zoom["at"] = anchors.make(words, zoom["at"]["w"] + 1, "start")
    zoom["until"] = anchors.make(words, zoom["until"]["w"] + 1, "end")
    zoom2 = deepcopy(zoom)
    zoom2["id"] = "z3"
    zoom2["at"] = anchors.make(words, zoom["at"]["w"] + 1, "start")
    zoom2["until"] = anchors.make(words, zoom["until"]["w"] + 1, "end")
    bad["events"] = [bad["events"][0], zoom, zoom2]
    assert any("fixed intervals" in item for item in validate(bad, words))

    short = deepcopy(plan)
    short["segments"] = [deepcopy(short["segments"][0])]
    short["segments"][0]["to"] = anchors.make(words, 1, "end")
    short["events"] = []
    assert any("at least 3 seconds" in item for item in validate(short, words))


def test_auto_plan_rate_determinism_target_and_removed_silence() -> None:
    measure, words, card = fixture_documents()
    plan = auto_plan(measure, words, card)
    assert plan == auto_plan(measure, words, card)
    assert validate(plan, words) == []
    timeline = compile(plan, words, measure["source"])
    duration = timeline["output"]["frames"] / 30
    assert duration <= 18.0
    zooms = [event for event in timeline["events"] if event["type"] in {"punch_in", "slow_push"}]
    assert abs(len(zooms) - duration / 10) <= 1

    target = auto_plan(measure, words, card, target_s=8)
    target_timeline = compile(target, words, measure["source"])
    assert target_timeline["output"]["frames"] / 30 <= 8.2


def test_false_start_keeps_second_index_and_no_speech() -> None:
    measure, words, card = fixture_documents()
    repeated = deepcopy(words)
    # the same word said again after a 0.35 s pause: the first take goes, the last one stays
    repeated[0] = {"i": 0, "text": "şey", "start_s": 0.1, "end_s": 0.2, "prob": 1.0}
    repeated[1] = {"i": 1, "text": "şey", "start_s": 0.55, "end_s": 0.7, "prob": 1.0}
    plan = auto_plan(measure, repeated, card, lang="tr")
    assert plan["segments"][0]["from"]["w"] == 1
    # the same word twice with no pause ("çok çok") is deliberate and never cut
    deliberate = deepcopy(words)
    deliberate[0] = {"i": 0, "text": "çok", "start_s": 0.1, "end_s": 0.3, "prob": 1.0}
    deliberate[1] = {"i": 1, "text": "çok", "start_s": 0.35, "end_s": 0.6, "prob": 1.0}
    assert auto_plan(measure, deliberate, card, lang="tr")["segments"][0]["from"]["w"] == 0
    with pytest.raises(ValueError, match="no speech found / konuşma bulunamadı"):
        auto_plan(measure, words[:2], card)


def test_cli_validate_paths_with_spaces_and_turkish(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plan, words, _measure, _card = _good()
    folder = tmp_path / "Türkçe plan alanı"
    folder.mkdir()
    words_path = folder / "sözcükler.json"
    words_path.write_text(
        json.dumps(
            {
                "schema": "editmetry.words/v1",
                "source_sha256": "a" * 64,
                "language": "en",
                "model": "fixture-truth",
                "words": words,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    plan["source"]["words_file"] = words_path.name
    plan_path = folder / "iyi plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    assert validate_main(argparse.Namespace(plan_json=str(plan_path))) == 0
    assert capsys.readouterr().out == ""
    plan["segments"][0]["from"]["text"] = "bad"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    assert validate_main(argparse.Namespace(plan_json=str(plan_path))) == 1
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == len(validate(plan, words))


def test_plan_cli_without_auto_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = tmp_path / "never.json"
    args = argparse.Namespace(
        raw_measure_json="missing.json",
        style_card_json="missing-card.json",
        out=str(output),
        auto=False,
        target_seconds=None,
    )
    assert auto_main(args) == 2
    assert not output.exists()
    assert "model" in capsys.readouterr().err.lower()


def test_plan_cli_no_speech_and_successful_relative_words_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = Path(__file__).resolve().parents[2]
    examples = root / "schemas" / "examples"
    measure = json.loads((examples / "measure.valid.json").read_text(encoding="utf-8"))
    card = json.loads((examples / "style-card.valid.json").read_text(encoding="utf-8"))
    inputs = tmp_path / "girdi alanı"
    outputs = tmp_path / "çıktı alanı"
    inputs.mkdir()
    measure_path = inputs / "ham ölçüm.json"
    card_path = inputs / "stil kartı.json"
    words_path = inputs / "words.json"
    measure_path.write_text(json.dumps(measure), encoding="utf-8")
    card_path.write_text(json.dumps(card), encoding="utf-8")

    two_words = json.loads((examples / "words.valid.json").read_text(encoding="utf-8"))
    words_path.write_text(json.dumps(two_words), encoding="utf-8")
    output = outputs / "plan.json"
    args = argparse.Namespace(
        raw_measure_json=str(measure_path),
        style_card_json=str(card_path),
        out=str(output),
        auto=True,
        target_seconds=None,
    )
    assert auto_main(args) == 2
    assert "no speech found / konuşma bulunamadı" in capsys.readouterr().err
    assert not output.exists()

    _fixture_measure, fixture_words, _fixture_card = fixture_documents()
    words_doc = {
        "schema": "editmetry.words/v1",
        "source_sha256": measure["source"]["sha256"],
        "language": "en",
        "model": "fixture-truth",
        "words": fixture_words,
    }
    words_path.write_text(json.dumps(words_doc), encoding="utf-8")
    assert auto_main(args) == 0
    written = json.loads(output.read_text(encoding="utf-8"))
    assert not Path(written["source"]["words_file"]).is_absolute()
    assert validate_main(argparse.Namespace(plan_json=str(output))) == 0


def test_elements_and_injectable_defaults(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    element_files = [
        "hard_cut.json",
        "jump_cut.json",
        "punch_in.json",
        "slow_push.json",
        "caption_chunks.json",
        "caption_active_word.json",
    ]
    copied = tmp_path / "elements"
    copied.mkdir()
    for name in element_files:
        source = root / "elements" / name
        document = json.loads(source.read_text(encoding="utf-8"))
        assert schema_errors(document, "element") == []
        shutil.copyfile(source, copied / name)

    punch_path = copied / "punch_in.json"
    punch = json.loads(punch_path.read_text(encoding="utf-8"))
    punch["params"]["properties"]["ramp_f"]["default"] = 9
    punch_path.write_text(json.dumps(punch), encoding="utf-8")
    plan, words, measure, _card = _good()
    timeline = compile(plan, words, measure["source"], elements_dir=copied)
    punch_events = [event for event in timeline["events"] if event["type"] == "punch_in"]
    assert punch_events[0]["params"]["ramp_f"] == 9

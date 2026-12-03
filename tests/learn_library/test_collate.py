from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

import pytest

from editmetry.learn.collate import collate, main
from editmetry.measure.bundle import measure
from editmetry.paths import repo_root
from editmetry import proc
from tests.fixtures.make_fixture import build

from learn_library_helpers import event, make_library, make_work, write_json


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_collate_is_byte_deterministic(tmp_path: Path):
    work, _prepare, _observation = make_work(tmp_path)
    first = collate(work, work / "first.json")
    second = collate(work, work / "second.json")
    assert first.read_bytes() == second.read_bytes()
    assert _read(first)["events"][0]["id"] == "e0001"


def test_collate_merges_overlap_and_keeps_core_copy(tmp_path: Path):
    work, prepare, observation = make_work(tmp_path)
    prepare["chunks"] = [
        {"id": "c01", "core_start_f": 0, "core_end_f": 300, "start_f": 0, "end_f": 330, "strips": [], "words": None, "attention": []},
        {"id": "c02", "core_start_f": 300, "core_end_f": 600, "start_f": 270, "end_f": 600, "strips": [], "words": None, "attention": []},
    ]
    write_json(work / "prepare.json", prepare)
    left = copy.deepcopy(observation)
    left.update(chunk="c01", start_f=0, end_f=330)
    left["events"] = [event("c01-e01", "zoom", 300, 310)]
    left["events"][0]["what"] = "Margin copy."
    right = copy.deepcopy(observation)
    right.update(chunk="c02", start_f=270, end_f=600)
    right["events"] = [event("c02-e01", "zoom", 301, 311)]
    right["events"][0]["what"] = "Core copy."
    write_json(work / "observations" / "c01.json", left, "observations")
    write_json(work / "observations" / "c02.json", right, "observations")
    result = _read(collate(work))
    assert len(result["events"]) == 1
    assert result["events"][0]["what"] == "Core copy."
    assert result["events"][0]["chunks"] == ["c01", "c02"]


def test_missing_chunk_exits_one_and_names_chunk(tmp_path: Path, capsys):
    work, prepare, _observation = make_work(tmp_path)
    prepare["chunks"].append({"id": "c02", "core_start_f": 300, "core_end_f": 600, "start_f": 270, "end_f": 600, "strips": [], "words": None, "attention": []})
    write_json(work / "prepare.json", prepare)
    args = type("Args", (), {"work_dir": str(work), "out": None})()
    assert main(args) == 1
    assert "c02" in capsys.readouterr().err


def test_crosscheck_matches_and_reports_both_sides(tmp_path: Path):
    work, _prepare, observation = make_work(tmp_path)
    observation["events"] = [
        event("c01-cut", "cut", 300, 301),
        event("c01-zoom", "zoom", 330, 342),
        event("c01-invented", "zoom", 100, 110),
    ]
    write_json(work / "observations" / "c01.json", observation, "observations")
    timeline = _read(collate(work))
    assert timeline["crosscheck"]["cut"]["matched"] == 1
    assert timeline["crosscheck"]["motion"]["matched"] == 1
    assert [100, 110] in timeline["crosscheck"]["motion"]["watchers_only"]
    observation["events"] = [item for item in observation["events"] if item["kind"] != "cut"]
    write_json(work / "observations" / "c01.json", observation, "observations")
    timeline = _read(collate(work))
    assert timeline["crosscheck"]["cut"]["engine_only"] == [300]


def _truth_event(kind: str, start_f: int, end_f: int, event_id: str) -> dict:
    return event(event_id, kind, start_f, end_f)


def _fixture_work(tmp_path: Path) -> tuple[Path, dict, list[dict]]:
    media = tmp_path / "media"
    truth_path = build(media, "base", (540, 960))
    truth = _read(truth_path)
    video = media / "base.mp4"
    work = tmp_path / "fixture-work"
    measure_path = measure(video, work / "measure", speech=False)
    measured = _read(measure_path)
    source = measured["source"]
    chunks = [
        {"id": "c01", "core_start_f": 0, "core_end_f": 200, "start_f": 0, "end_f": 230, "strips": [], "words": None, "attention": []},
        {"id": "c02", "core_start_f": 200, "core_end_f": 400, "start_f": 170, "end_f": 430, "strips": [], "words": None, "attention": []},
        {"id": "c03", "core_start_f": 400, "core_end_f": 600, "start_f": 370, "end_f": 600, "strips": [], "words": None, "attention": []},
    ]
    prepare = {"schema": "editmetry.prepare/v1", "source": source, "layout": {}, "strips": [], "overview": [], "chunks": chunks}
    write_json(work / "prepare.json", prepare)
    truth_events: list[dict] = []
    sequence = 1
    for shot in truth["shots"][1:]:
        truth_events.append(_truth_event("cut", shot["start_f"], shot["start_f"] + 1, f"source-e{sequence:02d}"))
        sequence += 1
    for motion in truth["motion"]:
        truth_events.append(_truth_event("zoom", motion["start_f"], motion["end_f"], f"source-e{sequence:02d}"))
        sequence += 1
    for caption in truth["caption_groups"]:
        truth_events.append(_truth_event("caption_style", caption["start_f"], caption["end_f"], f"source-e{sequence:02d}"))
        sequence += 1
    for chunk in chunks:
        events = []
        for truth_event in truth_events:
            if chunk["start_f"] <= truth_event["start_f"] and truth_event["end_f"] <= chunk["end_f"]:
                item = copy.deepcopy(truth_event)
                item["id"] = f"{chunk['id']}-e{len(events) + 1:02d}"
                events.append(item)
        observation = {
            "schema": "editmetry.observations/v1", "source_sha256": source["sha256"],
            "chunk": chunk["id"], "start_f": chunk["start_f"], "end_f": chunk["end_f"],
            "observer": {"model": "fixture-watcher", "pass": 1}, "events": events, "notes": "",
        }
        write_json(work / "observations" / f"{chunk['id']}.json", observation, "observations")
    return work, truth, truth_events


@pytest.mark.slow
def test_fixture_collation_and_real_measure_crosscheck(tmp_path: Path):
    work, truth, truth_events = _fixture_work(tmp_path)
    first = collate(work, work / "timeline-one.json")
    second = collate(work, work / "timeline-two.json")
    assert first.read_bytes() == second.read_bytes()
    timeline = _read(first)
    assert len(timeline["events"]) == len(truth_events)
    assert [item["id"] for item in timeline["events"]] == [f"e{index:04d}" for index in range(1, len(truth_events) + 1)]
    assert any(len(item["chunks"]) == 2 for item in timeline["events"])
    assert timeline["crosscheck"]["cut"]["matched"] == len(truth["shots"]) - 1

    removed_cut = truth["shots"][1]["start_f"]
    for path in sorted((work / "observations").glob("c*.json")):
        document = _read(path)
        document["events"] = [item for item in document["events"] if not (item["kind"] == "cut" and item["start_f"] == removed_cut)]
        write_json(path, document, "observations")
    removed = _read(collate(work, work / "removed.json"))
    assert removed_cut in removed["crosscheck"]["cut"]["engine_only"]

    path = work / "observations" / "c03.json"
    document = _read(path)
    document["events"].append(event("c03-invented", "zoom", 560, 570))
    write_json(path, document, "observations")
    invented = _read(collate(work, work / "invented.json"))
    assert [560, 570] in invented["crosscheck"]["motion"]["watchers_only"]


@pytest.mark.parametrize(
    "arguments, expected",
    [
        (["verify", "{valid}"], 0),
        (["verify", "{invalid}"], 1),
        (["verify", "{missing}"], 2),
        (["collate", "{work}"], 0),
        (["library", "list", "--library", "{library}"], 0),
    ],
)
def test_python_module_cli_exit_codes(tmp_path: Path, arguments: list[str], expected: int):
    work, _prepare, _observation = make_work(tmp_path)
    library, _editor, _effect = make_library(tmp_path)
    valid = work / "observations" / "c01.json"
    invalid = tmp_path / "invalid.json"
    invalid.write_text('{"schema":"editmetry.rules/v1"}\n', encoding="utf-8")
    values = {"{valid}": str(valid), "{invalid}": str(invalid), "{missing}": str(tmp_path / "missing.json"), "{work}": str(work), "{library}": str(library)}
    expanded = [values.get(value, value) for value in arguments]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(repo_root() / "src")
    result = proc.run(
        [sys.executable, "-m", "editmetry", *expanded],
        cwd=repo_root(),
        env=environment,
        check=False,
    )
    assert result.returncode == expected, result.stdout + result.stderr

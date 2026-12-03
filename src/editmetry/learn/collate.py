"""Merge watcher observations and cross-check them against measurements."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any, Callable

from editmetry.schema import errors as schema_errors

from .verify import verify


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name}: JSON root must be an object")
    return value


def _same_event(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if left.get("kind") != right.get("kind") or left.get("chunk") == right.get("chunk"):
        return False
    if left.get("kind") == "cut":
        return abs(int(left["start_f"]) - int(right["start_f"])) <= 1
    intersection = max(0, min(int(left["end_f"]), int(right["end_f"])) - max(int(left["start_f"]), int(right["start_f"])))
    union = max(int(left["end_f"]), int(right["end_f"])) - min(int(left["start_f"]), int(right["start_f"]))
    return union > 0 and intersection / union >= 0.5


def _in_core(event: dict[str, Any], chunks: dict[str, dict[str, Any]]) -> bool:
    chunk = chunks[event["chunk"]]
    return int(chunk["core_start_f"]) <= int(event["start_f"]) < int(chunk["core_end_f"])


def _merge_events(observations: list[dict[str, Any]], chunks: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    raw: list[dict[str, Any]] = []
    for document in observations:
        for event in document["events"]:
            item = copy.deepcopy(event)
            item["chunk"] = document["chunk"]
            raw.append(item)
    raw.sort(key=lambda item: (item["start_f"], item["kind"], item["chunk"], item["id"]))
    merged: list[dict[str, Any]] = []
    for candidate in raw:
        duplicate_index = next((index for index, item in enumerate(merged) if _same_event(item, candidate)), None)
        if duplicate_index is None:
            candidate["chunks"] = [candidate["chunk"]]
            merged.append(candidate)
            continue
        current = merged[duplicate_index]
        chunks_seen = sorted(set(current["chunks"]) | {candidate["chunk"]})
        evidence = sorted(set(current["evidence_f"]) | set(candidate["evidence_f"]))
        if _in_core(candidate, chunks) and not _in_core(current, chunks):
            candidate["chunks"] = chunks_seen
            candidate["evidence_f"] = evidence
            merged[duplicate_index] = candidate
        else:
            current["chunks"] = chunks_seen
            current["evidence_f"] = evidence
    merged.sort(key=lambda item: (item["start_f"], item["kind"]))
    result: list[dict[str, Any]] = []
    for index, item in enumerate(merged, 1):
        result.append(
            {
                "id": f"e{index:04d}",
                "chunks": item["chunks"],
                **{key: value for key, value in item.items() if key not in {"id", "chunk", "chunks"}},
            }
        )
    return result


def _match(
    engine: list[Any],
    watchers: list[Any],
    matches: Callable[[Any, Any], bool],
) -> dict[str, Any]:
    watcher_to_engine: dict[int, int] = {}

    def augment(engine_index: int, visited: set[int]) -> bool:
        for watcher_index, watcher_item in enumerate(watchers):
            if watcher_index in visited or not matches(engine[engine_index], watcher_item):
                continue
            visited.add(watcher_index)
            previous = watcher_to_engine.get(watcher_index)
            if previous is None or augment(previous, visited):
                watcher_to_engine[watcher_index] = engine_index
                return True
        return False

    for engine_index in range(len(engine)):
        augment(engine_index, set())
    matched_engine = set(watcher_to_engine.values())
    matched_watchers = set(watcher_to_engine)
    return {
        "engine": len(engine),
        "watchers": len(watchers),
        "matched": len(matched_engine),
        "engine_only": [item for index, item in enumerate(engine) if index not in matched_engine],
        "watchers_only": [item for index, item in enumerate(watchers) if index not in matched_watchers],
    }


def _range_match(left: list[int], right: list[int]) -> bool:
    overlap = max(0, min(left[1], right[1]) - max(left[0], right[0]))
    shorter = min(left[1] - left[0], right[1] - right[0])
    return shorter > 0 and overlap >= shorter / 2


def _text_ranges(events: list[dict[str, Any]]) -> list[list[int]]:
    pending: dict[str, list[dict[str, Any]]] = {}
    result: list[list[int]] = []
    for event in events:
        if event["kind"] not in {"text_in", "text_out"}:
            continue
        key = json.dumps(event.get("box_norm"), sort_keys=True)
        if event["kind"] == "text_in":
            pending.setdefault(key, []).append(event)
        elif pending.get(key):
            start = pending[key].pop(0)
            result.append([int(start["start_f"]), int(event["end_f"])])
    return result


def _crosscheck(measure: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    engine_cuts = [int(shot["start_f"]) for shot in measure.get("shots", [])[1:]]
    watcher_cuts = [int(event["start_f"]) for event in events if event["kind"] == "cut"]
    engine_motion = [[int(item["start_f"]), int(item["end_f"])] for item in measure.get("motion", [])]
    watcher_motion = [[int(event["start_f"]), int(event["end_f"])] for event in events if event["kind"] in {"zoom", "pan", "shake"}]
    engine_text = [[int(item["start_f"]), int(item["end_f"])] for item in measure.get("text", [])]
    watcher_text = _text_ranges(events)
    return {
        "cut": _match(engine_cuts, watcher_cuts, lambda left, right: abs(left - right) <= 2),
        "motion": _match(engine_motion, watcher_motion, _range_match),
        "text": _match(engine_text, watcher_text, _range_match),
    }


def collate(work_dir: str | Path, out: str | Path | None = None) -> Path:
    """Write a deterministic learned timeline for *work_dir* and return its path."""
    work = Path(work_dir)
    prepare = _read_json(work / "prepare.json")
    if prepare.get("schema") != "editmetry.prepare/v1":
        raise ValueError("prepare.json: unexpected schema")
    chunk_list = prepare.get("chunks")
    if not isinstance(chunk_list, list):
        raise ValueError("prepare.json: chunks must be a list")
    chunks = {item["id"]: item for item in chunk_list if isinstance(item, dict) and isinstance(item.get("id"), str)}
    missing = [chunk_id for chunk_id in chunks if not (work / "observations" / f"{chunk_id}.json").is_file()]
    if missing:
        raise ValueError(f"missing observation chunk(s): {', '.join(missing)}")
    observations: list[dict[str, Any]] = []
    for chunk_id in chunks:
        path = work / "observations" / f"{chunk_id}.json"
        problems = verify(path, work)
        if problems:
            raise ValueError(f"{chunk_id}: {problems[0]}")
        observations.append(_read_json(path))
    measure = _read_json(work / "measure" / "measure.json")
    measure_problems = schema_errors(measure, "measure")
    if measure_problems:
        raise ValueError(f"measure.json: {measure_problems[0]}")
    events = _merge_events(observations, chunks)
    source = prepare.get("source", {})
    timeline = {
        "schema": "editmetry.learned-timeline/v1",
        "source": {
            "sha256": source["sha256"], "fps": source["fps"], "width": source["width"],
            "height": source["height"], "frames": source["frames"], "duration_s": source["duration_s"],
        },
        "events": events,
        "crosscheck": _crosscheck(measure, events),
    }
    problems = schema_errors(timeline, "learned-timeline")
    if problems:
        raise ValueError(f"learned-timeline.json: {problems[0]}")
    output = Path(out) if out is not None else work / "learned-timeline.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(timeline, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return output


def main(args: Any) -> int:
    """CLI entry point for ``editmetry collate``."""
    work = Path(args.work_dir)
    if not work.is_dir():
        print(f"editmetry: work folder does not exist: {work} / çalışma klasörü yok: {work}", file=sys.stderr)
        return 2
    try:
        collate(work, getattr(args, "out", None))
    except (OSError, KeyError, TypeError, json.JSONDecodeError, ValueError) as exc:
        print(f"editmetry: collate failed: {exc} / birleştirme başarısız: {exc}", file=sys.stderr)
        return 1
    return 0

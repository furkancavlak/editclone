"""Semantic validation for edit plans."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from editmetry.paths import elements_dir as default_elements_dir
from editmetry.schema import errors as schema_errors

from . import anchors
from .budget import check_layers


_EPS = 1e-8


def _load_element(element_id: str, root: Path) -> tuple[dict | None, str | None]:
    path = root / f"{element_id}.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, f"unknown element {element_id!r}"
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"cannot load element {element_id!r}: {exc}"
    problems = schema_errors(value, "element")
    if problems:
        return None, f"invalid element {element_id!r}: {problems[0]}"
    return value, None


def _inside_word(value: float, words: list[dict]) -> bool:
    return any(float(word["start_s"]) + _EPS < value < float(word["end_s"]) - _EPS for word in words)


def _segment_ranges(plan: dict, words: list[dict], found: list[str]) -> list[tuple[int, float, float]]:
    ranges: list[tuple[int, float, float]] = []
    for index, segment in enumerate(plan.get("segments", [])):
        if not isinstance(segment, dict):
            continue
        values: dict[str, float] = {}
        for name in ("from", "to"):
            try:
                values[name] = anchors.resolve(segment.get(name), words)
            except ValueError as exc:
                found.append(f"segments[{index}].{name}: {exc}")
        if len(values) != 2:
            continue
        start, end = values["from"], values["to"]
        if start >= end - _EPS:
            found.append(f"segments[{index}].to: must be after from")
        if _inside_word(start, words):
            found.append(f"segments[{index}].from: boundary falls inside a word")
        if _inside_word(end, words):
            found.append(f"segments[{index}].to: boundary falls inside a word")
        ranges.append((index, start, end))
    for left in range(len(ranges)):
        li, ls, le = ranges[left]
        for right in range(left + 1, len(ranges)):
            ri, rs, re = ranges[right]
            if max(ls, rs) < min(le, re) - _EPS:
                found.append(f"segments[{ri}].from: overlaps segments[{li}]")
    if ranges and sum(max(0.0, end - start) for _, start, end in ranges) < 3.0 - _EPS:
        found.append("segments: total kept length must be at least 3 seconds")
    return ranges


def _map_time(value: float, ranges: list[tuple[int, float, float]]) -> int | None:
    cursor = 0
    for _index, start, end in ranges:
        length = max(0, round((end - start) * 30))
        if start - _EPS <= value <= end + _EPS:
            return cursor + min(length, max(0, round((value - start) * 30)))
        cursor += length
    return None


def _param_errors(action: dict, element: dict) -> list[str]:
    params = {key: value for key, value in action.items() if key != "type"}
    schema = element.get("params", {})
    for name, spec in schema.get("properties", {}).items():
        if name not in params and isinstance(spec, dict) and "default" in spec:
            params[name] = spec["default"]
    return sorted(issue.message for issue in Draft202012Validator(schema).iter_errors(params))


def validate(plan: dict, words: list[dict], elements_dir: str | Path | None = None) -> list[str]:
    """Return stable, path-prefixed plan problems; an empty list means valid."""
    found = list(schema_errors(plan, "edit-plan"))
    if not isinstance(plan, dict):
        return sorted(set(found))
    root = Path(elements_dir) if elements_dir is not None else default_elements_dir()
    ranges = _segment_ranges(plan, words, found)
    framed: list[dict[str, Any]] = []
    elements: dict[str, dict] = {}

    for index, event in enumerate(plan.get("events", [])):
        if not isinstance(event, dict):
            continue
        times: dict[str, float] = {}
        for name in ("at", "until"):
            if name not in event:
                continue
            try:
                times[name] = anchors.resolve(event[name], words)
            except ValueError as exc:
                found.append(f"events[{index}].{name}: {exc}")
        mapped: dict[str, int] = {}
        for name, value in times.items():
            frame = _map_time(value, ranges)
            if frame is None:
                found.append(f"events[{index}].{name}: anchor is inside removed material")
            else:
                mapped[name] = frame
        if "at" in mapped and "until" in mapped and mapped["until"] <= mapped["at"]:
            found.append(f"events[{index}].until: must be after at in output order")

        action = event.get("action")
        element_id = action.get("type") if isinstance(action, dict) else None
        element: dict | None = None
        if isinstance(element_id, str):
            if element_id in elements:
                element = elements[element_id]
            else:
                element, problem = _load_element(element_id, root)
                if problem:
                    found.append(f"events[{index}].action.type: {problem}")
                elif element is not None:
                    elements[element_id] = element
            if element is not None:
                if event.get("track") != element.get("track"):
                    found.append(f"events[{index}].track: must match element track {element.get('track')!r}")
                for problem in _param_errors(action, element):
                    found.append(f"events[{index}].action: {problem}")
        if "at" in mapped:
            end = mapped.get("until", mapped["at"] + 1)
            framed.append(
                {
                    "index": index,
                    "track": event.get("track"),
                    "type": element_id,
                    "out_start_f": mapped["at"],
                    "out_end_f": max(mapped["at"] + 1, end),
                }
            )

    for problem in check_layers(framed):
        found.append(problem)

    by_type: dict[str, list[dict]] = {}
    for item in framed:
        if isinstance(item.get("type"), str):
            by_type.setdefault(item["type"], []).append(item)
    total_frames = sum(max(0, round((end - start) * 30)) for _, start, end in ranges)
    word_starts = [
        frame
        for word in words
        if (frame := _map_time(float(word["start_s"]), ranges)) is not None
    ]
    cut_frames: list[int] = []
    cursor = 0
    for _index, start, end in ranges[:-1]:
        cursor += max(0, round((end - start) * 30))
        cut_frames.append(cursor)
    for item in framed:
        item["word_starts"] = word_starts
        item["cut_frames"] = cut_frames
    # Re-run now that content-aware monotony metadata is available.  Set
    # de-duplication below keeps the layer findings from the first pass stable.
    for problem in check_layers(framed):
        found.append(problem)

    for element_id, items in by_type.items():
        element = elements.get(element_id)
        if not element:
            continue
        items.sort(key=lambda item: item["out_start_f"])
        cooldown = int(element.get("cooldown_f", 0))
        for previous, current in zip(items, items[1:]):
            if current["out_start_f"] - previous["out_start_f"] < cooldown:
                found.append(f"events[{current['index']}].at: {element_id} cooldown is {cooldown} frames")
        allowed = int(element.get("max_per_minute", 1)) * max(total_frames, 1) / 1800
        if len(items) > max(1, int(allowed + 0.999999)):
            found.append(f"events: {element_id} exceeds max_per_minute {element.get('max_per_minute')}")
        timing = element.get("timing", {})
        minimum, maximum = int(timing.get("min_f", 0)), int(timing.get("max_f", 0))
        for item in items:
            duration = item["out_end_f"] - item["out_start_f"]
            if duration < minimum:
                found.append(f"events[{item['index']}].until: {element_id} must last at least {minimum} frames")
            # punch_in timing describes its ramp (validated by ramp_f); the
            # event itself intentionally holds until its ``until`` anchor.
            if maximum and element_id != "punch_in" and duration > maximum:
                found.append(f"events[{item['index']}].until: {element_id} may last at most {maximum} frames")
            if element_id == "punch_in":
                event = plan["events"][item["index"]]
                if event.get("at", {}).get("edge") != "start":
                    found.append(f"events[{item['index']}].at: punch_in must start on a word")
    return sorted(set(found))


def main(args: Any) -> int:
    """CLI entry point for ``editmetry validate``."""
    plan_path = Path(args.plan_json)
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        source = plan.get("source", {})
        words_path = Path(source["words_file"])
        if not words_path.is_absolute():
            words_path = plan_path.parent / words_path
        words_doc = json.loads(words_path.read_text(encoding="utf-8"))
        word_problems = schema_errors(words_doc, "words")
        if word_problems:
            raise ValueError("; ".join(word_problems))
        problems = validate(plan, words_doc["words"])
    except (OSError, KeyError, TypeError, json.JSONDecodeError, ValueError) as exc:
        problems = [f"$: {exc}"]
    for problem in problems:
        print(problem)
    return 1 if problems else 0

"""Load and validate Editmetry JSON documents."""
from __future__ import annotations

import json
from collections import Counter
from functools import lru_cache
from typing import Any

from jsonschema import Draft202012Validator

from editmetry.paths import schemas_dir


NAMES = (
    "measure",
    "words",
    "style-card",
    "edit-plan",
    "quality-report",
    "element",
    "fixture-truth",
    "timeline",
    "prepare",
)

_GATE_IDS = (
    "file_integrity",
    "black_or_frozen",
    "plan_coverage",
    "audio_levels",
    "caption_timing",
    "safe_area",
    "face_overlap",
    "av_sync",
)
_METRIC_IDS = (
    "cuts_per_10s",
    "shot_len_median",
    "zooms_per_10s",
    "zoom_scale_median",
    "caption_words_per_group",
    "caption_coverage",
    "sfx_per_10s",
    "speech_gap_p90",
)


@lru_cache(maxsize=len(NAMES))
def load(name: str) -> dict:
    """Return a cached schema document for *name*."""
    if name not in NAMES:
        raise ValueError(f"unknown schema: {name}")
    with (schemas_dir() / f"{name}.schema.json").open(encoding="utf-8") as handle:
        schema = json.load(handle)
    if not isinstance(schema, dict):
        raise ValueError(f"schema is not an object: {name}")
    return schema


def _path(parts: Any) -> str:
    result = ""
    for part in parts:
        if isinstance(part, int):
            result += f"[{part}]"
        else:
            result += ("." if result else "") + str(part)
    return result or "$"


def _schema_errors(obj: object, name: str) -> list[str]:
    validator = Draft202012Validator(load(name))
    found = []
    for issue in validator.iter_errors(obj):
        found.append(f"{_path(issue.absolute_path)}: {issue.message}")
    return found


def _measure_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return []
    found: list[str] = []
    shots = obj.get("shots")
    source = obj.get("source")
    if isinstance(shots, list) and shots:
        first = shots[0]
        if isinstance(first, dict) and first.get("start_f") != 0:
            found.append("shots[0].start_f: first shot must start at frame 0")
        for index, shot in enumerate(shots):
            if not isinstance(shot, dict):
                continue
            start = shot.get("start_f")
            end = shot.get("end_f")
            if isinstance(start, int) and isinstance(end, int) and end <= start:
                found.append(f"shots[{index}].end_f: must be greater than start_f")
            if index and isinstance(shots[index - 1], dict):
                previous_end = shots[index - 1].get("end_f")
                if isinstance(start, int) and isinstance(previous_end, int) and start != previous_end:
                    found.append(f"shots[{index}].start_f: must equal previous end_f")
        last = shots[-1]
        if isinstance(last, dict) and isinstance(source, dict):
            end = last.get("end_f")
            frames = source.get("frames")
            if isinstance(end, int) and isinstance(frames, int) and end != frames:
                found.append("shots[-1].end_f: must equal source.frames")

    for field in ("motion", "text", "caption_groups"):
        entries = obj.get(field)
        if not isinstance(entries, list):
            continue
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            start = entry.get("start_f")
            end = entry.get("end_f")
            if isinstance(start, int) and isinstance(end, int) and end <= start:
                found.append(f"{field}[{index}].end_f: must be greater than start_f")

    motion = obj.get("motion")
    if isinstance(motion, list) and isinstance(shots, list):
        for index, entry in enumerate(motion):
            if not isinstance(entry, dict):
                continue
            shot_index = entry.get("shot")
            if not isinstance(shot_index, int) or isinstance(shot_index, bool):
                continue
            if shot_index < 0 or shot_index >= len(shots):
                found.append(f"motion[{index}].shot: must name a valid shot index")
                continue
            shot = shots[shot_index]
            if not isinstance(shot, dict):
                continue
            start = entry.get("start_f")
            end = entry.get("end_f")
            shot_start = shot.get("start_f")
            shot_end = shot.get("end_f")
            if all(isinstance(value, int) for value in (start, end, shot_start, shot_end)):
                if start < shot_start or end > shot_end:
                    found.append(f"motion[{index}]: frames must lie inside its shot")
                if entry.get("kind") == "punch_in" and end - start > 15:
                    found.append(f"motion[{index}].end_f: punch_in may last at most 15 frames")

    speech = obj.get("speech")
    if isinstance(speech, dict) and isinstance(speech.get("silences"), list):
        for index, silence in enumerate(speech["silences"]):
            if not isinstance(silence, dict):
                continue
            start = silence.get("start_s")
            end = silence.get("end_s")
            if isinstance(start, (int, float)) and isinstance(end, (int, float)):
                if end - start + 1e-9 < 0.15:
                    found.append(
                        f"speech.silences[{index}].end_s: silence must last at least 0.15 seconds"
                    )
    return found


def _words_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict) or not isinstance(obj.get("words"), list):
        return []
    words = obj["words"]
    found: list[str] = []
    for index, word in enumerate(words):
        if not isinstance(word, dict):
            continue
        if word.get("i") != index:
            found.append(f"words[{index}].i: must count from 0 without gaps")
        start = word.get("start_s")
        end = word.get("end_s")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end <= start:
            found.append(f"words[{index}].end_s: must be greater than start_s")
        if index + 1 < len(words) and isinstance(words[index + 1], dict):
            next_start = words[index + 1].get("start_s")
            if isinstance(end, (int, float)) and isinstance(next_start, (int, float)) and end > next_start:
                found.append(f"words[{index + 1}].start_s: must not overlap the previous word")
    return found


def _exactly_once(items: object, expected: tuple[str, ...], path: str) -> list[str]:
    if not isinstance(items, list):
        return []
    counts = Counter(item.get("id") for item in items if isinstance(item, dict))
    found = []
    for item_id in expected:
        if counts[item_id] != 1:
            found.append(f"{path}: id {item_id!r} must appear exactly once")
    return found


def _quality_report_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return []
    found = _exactly_once(obj.get("gates"), _GATE_IDS, "gates")
    found.extend(_exactly_once(obj.get("metrics"), _METRIC_IDS, "metrics"))
    metrics = obj.get("metrics")
    if isinstance(metrics, list):
        expected_count = len(metrics)
        in_range_count = sum(
            item.get("in_range") is True for item in metrics if isinstance(item, dict)
        )
        if obj.get("metric_count") != expected_count:
            found.append("metric_count: must equal the number of metrics")
        if obj.get("in_range_count") != in_range_count:
            found.append("in_range_count: must equal the number of in-range metrics")
    return found


def _edit_plan_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return []
    found: list[str] = []
    for field in ("segments", "events"):
        items = obj.get(field)
        if not isinstance(items, list):
            continue
        seen: set[str] = set()
        for index, item in enumerate(items):
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            item_id = item["id"]
            if item_id in seen:
                found.append(f"{field}[{index}].id: must be unique")
            seen.add(item_id)
    return found


def _timeline_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return []
    segments = obj.get("segments")
    output = obj.get("output")
    if not isinstance(segments, list) or not segments or not isinstance(output, dict):
        return []
    found: list[str] = []
    previous_end = 0
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            continue
        start = segment.get("out_start_f")
        end = segment.get("out_end_f")
        if isinstance(start, int) and start != previous_end:
            found.append(f"segments[{index}].out_start_f: segments must tile the output")
        if isinstance(start, int) and isinstance(end, int) and end <= start:
            found.append(f"segments[{index}].out_end_f: must be greater than out_start_f")
        if isinstance(end, int):
            previous_end = end
    frames = output.get("frames")
    if isinstance(frames, int) and previous_end != frames:
        found.append("segments[-1].out_end_f: must equal output.frames")
    return found


def _range_coverage_errors(
    items: object,
    start_key: str,
    end_key: str,
    frames: int | None,
    path: str,
) -> list[str]:
    if not isinstance(items, list) or not items:
        return []
    found: list[str] = []
    previous_end = 0
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        start = item.get(start_key)
        end = item.get(end_key)
        if isinstance(start, int) and start != previous_end:
            found.append(f"{path}[{index}].{start_key}: ranges must tile from frame 0 without gaps or overlap")
        if isinstance(start, int) and isinstance(end, int) and end <= start:
            found.append(f"{path}[{index}].{end_key}: must be greater than {start_key}")
        if isinstance(end, int):
            previous_end = end
    if isinstance(frames, int) and previous_end != frames:
        found.append(f"{path}[-1].{end_key}: must equal source.frames")
    return found


def _prepare_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return []
    source = obj.get("source")
    frames = source.get("frames") if isinstance(source, dict) else None
    frames = frames if isinstance(frames, int) else None
    found = _range_coverage_errors(obj.get("strips"), "start_f", "end_f", frames, "strips")
    found.extend(_range_coverage_errors(obj.get("overview"), "start_f", "end_f", frames, "overview"))
    found.extend(
        _range_coverage_errors(obj.get("chunks"), "core_start_f", "core_end_f", frames, "chunks")
    )

    strips = obj.get("strips")
    strip_ids = {
        item.get("id") for item in strips if isinstance(item, dict) and isinstance(item.get("id"), str)
    } if isinstance(strips, list) else set()
    chunks = obj.get("chunks")
    if isinstance(chunks, list):
        for index, chunk in enumerate(chunks):
            if not isinstance(chunk, dict):
                continue
            start = chunk.get("start_f")
            end = chunk.get("end_f")
            core_start = chunk.get("core_start_f")
            core_end = chunk.get("core_end_f")
            if all(isinstance(value, int) for value in (start, end, core_start, core_end)):
                if end <= start:
                    found.append(f"chunks[{index}].end_f: must be greater than start_f")
                if start > core_start or end < core_end:
                    found.append(f"chunks[{index}]: start_f/end_f must contain the core range")
            references = chunk.get("strips")
            if isinstance(references, list):
                for ref_index, strip_id in enumerate(references):
                    if isinstance(strip_id, str) and strip_id not in strip_ids:
                        found.append(
                            f"chunks[{index}].strips[{ref_index}]: must name an existing strip"
                        )
    return found


def errors(obj: object, name: str) -> list[str]:
    """Return stable, sorted schema and cross-field validation errors."""
    found = _schema_errors(obj, name)
    if name == "measure":
        found.extend(_measure_errors(obj))
    elif name == "words":
        found.extend(_words_errors(obj))
    elif name == "quality-report":
        found.extend(_quality_report_errors(obj))
    elif name == "edit-plan":
        found.extend(_edit_plan_errors(obj))
    elif name == "timeline":
        found.extend(_timeline_errors(obj))
    elif name == "prepare":
        found.extend(_prepare_errors(obj))
    return sorted(set(found))


def check(obj: object, name: str) -> None:
    """Raise ``ValueError`` when *obj* does not satisfy the named schema."""
    found = errors(obj, name)
    if found:
        raise ValueError("\n".join(found[:10]))

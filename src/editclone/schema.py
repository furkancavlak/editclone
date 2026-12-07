"""Load and validate EditClone JSON documents."""
from __future__ import annotations

import json
from collections import Counter
from functools import lru_cache
from typing import Any

from jsonschema import Draft202012Validator

from editclone.paths import elements_dir, schemas_dir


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
    "observations",
    "learned-timeline",
    "rules",
    "editor",
    "effect",
    "editor-effects",
    "overrides",
    "apply-plan",
    "voice-keep",
    "gates-report",
    "object-trace",
    "watch-coverage",
    "design",
    "used-objects",
    "planner-inputs",
    "matte",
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
_GENERALIZATION_TESTS = (
    "other_text",
    "other_duration",
    "other_color",
    "other_aspect",
    "other_background",
    "unseen_recording",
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


def _observations_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return []
    found: list[str] = []
    chunk_start = obj.get("start_f")
    chunk_end = obj.get("end_f")
    if isinstance(chunk_start, int) and isinstance(chunk_end, int) and chunk_end <= chunk_start:
        found.append("end_f: must be greater than start_f")
    events = obj.get("events")
    if not isinstance(events, list):
        return found
    seen: set[str] = set()
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        event_id = event.get("id")
        if isinstance(event_id, str):
            if event_id in seen:
                found.append(f"events[{index}].id: must be unique")
            seen.add(event_id)
        start = event.get("start_f")
        end = event.get("end_f")
        if isinstance(start, int) and isinstance(end, int):
            if end <= start:
                found.append(f"events[{index}].end_f: must be greater than start_f")
            if isinstance(chunk_start, int) and isinstance(chunk_end, int):
                if start < chunk_start or end > chunk_end:
                    found.append(f"events[{index}]: range must lie inside the chunk range")
        evidence = event.get("evidence_f")
        if isinstance(evidence, list) and all(isinstance(frame, int) for frame in evidence):
            if isinstance(chunk_start, int) and isinstance(chunk_end, int):
                for frame_index, frame in enumerate(evidence):
                    if frame < chunk_start or frame >= chunk_end:
                        found.append(
                            f"events[{index}].evidence_f[{frame_index}]: frame must lie inside the chunk range"
                        )
            if isinstance(start, int) and isinstance(end, int) and not any(
                start - 2 <= frame <= end + 2 for frame in evidence
            ):
                found.append(
                    f"events[{index}].evidence_f: at least one frame must be within 2 frames of the event range"
                )
            if event.get("kind") == "cut" and isinstance(start, int):
                required = {start - 1, start}
                if not required.issubset(evidence):
                    found.append(
                        f"events[{index}].evidence_f: a cut at frame {start} requires frames {start - 1} and {start}"
                    )
    return found


def _learned_timeline_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return []
    found: list[str] = []
    events = obj.get("events")
    if isinstance(events, list):
        expected_order = sorted(
            range(len(events)),
            key=lambda index: (
                events[index].get("start_f", -1) if isinstance(events[index], dict) else -1,
                events[index].get("kind", "") if isinstance(events[index], dict) else "",
            ),
        )
        if expected_order != list(range(len(events))):
            found.append("events: must be sorted by start_f then kind")
        for index, event in enumerate(events):
            if not isinstance(event, dict):
                continue
            if event.get("id") != f"e{index + 1:04d}":
                found.append(f"events[{index}].id: must be e{index + 1:04d} without gaps")
            start = event.get("start_f")
            end = event.get("end_f")
            if isinstance(start, int) and isinstance(end, int) and end <= start:
                found.append(f"events[{index}].end_f: must be greater than start_f")
    crosscheck = obj.get("crosscheck")
    if isinstance(crosscheck, dict):
        for kind in ("cut", "motion", "text"):
            item = crosscheck.get(kind)
            if not isinstance(item, dict):
                continue
            engine = item.get("engine")
            watchers = item.get("watchers")
            matched = item.get("matched")
            if not all(isinstance(value, int) for value in (engine, watchers, matched)):
                continue
            if matched > engine:
                found.append(f"crosscheck.{kind}.matched: must not exceed engine")
            if matched > watchers:
                found.append(f"crosscheck.{kind}.matched: must not exceed watchers")
            engine_only = item.get("engine_only")
            watchers_only = item.get("watchers_only")
            if isinstance(engine_only, list) and len(engine_only) != engine - matched:
                found.append(
                    f"crosscheck.{kind}.engine_only: length must equal engine minus matched"
                )
            if isinstance(watchers_only, list) and len(watchers_only) != watchers - matched:
                found.append(
                    f"crosscheck.{kind}.watchers_only: length must equal watchers minus matched"
                )
    return found


def _rules_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict) or not isinstance(obj.get("rules"), list):
        return []
    found: list[str] = []
    seen: set[str] = set()
    whole_edit = {"caption", "cut_rhythm", "sound", "structure"}
    for index, rule in enumerate(obj["rules"]):
        if not isinstance(rule, dict):
            continue
        rule_id = rule.get("id")
        if isinstance(rule_id, str):
            if rule_id in seen:
                found.append(f"rules[{index}].id: must be unique")
            seen.add(rule_id)
        support = rule.get("support")
        if isinstance(support, dict):
            videos = support.get("videos")
            times = support.get("times")
            opportunities = support.get("opportunities")
            status = rule.get("status")
            if status == "rule" and isinstance(videos, int) and videos < 2:
                found.append(f"rules[{index}].support.videos: rule needs at least 2 videos")
            if status == "candidate" and isinstance(times, int) and times < 2:
                found.append(f"rules[{index}].support.times: candidate needs at least 2 times")
            if isinstance(times, int) and times == 1 and status != "observation":
                found.append(f"rules[{index}].status: support.times 1 must be observation")
            if isinstance(times, int) and isinstance(opportunities, int) and times > opportunities:
                found.append(f"rules[{index}].support.times: must not exceed opportunities")
        does = rule.get("does")
        element = does.get("element") if isinstance(does, dict) else None
        if isinstance(element, str):
            learned_effect = element.startswith("effect:") and len(element) > len("effect:")
            if element not in whole_edit and not learned_effect and not (elements_dir() / f"{element}.json").is_file():
                found.append(f"rules[{index}].does.element: unknown element {element!r}")
        evidence = rule.get("evidence")
        if isinstance(evidence, list):
            for evidence_index, item in enumerate(evidence):
                if not isinstance(item, dict):
                    continue
                start = item.get("start_f")
                end = item.get("end_f")
                if isinstance(start, int) and isinstance(end, int) and end <= start:
                    found.append(
                        f"rules[{index}].evidence[{evidence_index}].end_f: must be greater than start_f"
                    )
    return found


def _editor_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict) or not isinstance(obj.get("sources"), list):
        return []
    found: list[str] = []
    for index, source in enumerate(obj["sources"]):
        if isinstance(source, dict) and source.get("frames_seen") != source.get("frames"):
            found.append(f"sources[{index}].frames_seen: must equal frames")
    return found


def _effect_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return []
    found: list[str] = []
    learned_from = obj.get("learned_from")
    if isinstance(learned_from, dict):
        start = learned_from.get("start_f")
        end = learned_from.get("end_f")
        if isinstance(start, int) and isinstance(end, int) and end <= start:
            found.append("learned_from.end_f: must be greater than start_f")
    params = obj.get("params")
    defaults = obj.get("defaults")
    if isinstance(params, dict) and isinstance(defaults, dict):
        try:
            Draft202012Validator.check_schema(params)
        except Exception as exc:  # jsonschema exposes several schema-error subclasses
            found.append(f"params: invalid JSON Schema: {exc}")
        else:
            for issue in Draft202012Validator(params).iter_errors(defaults):
                found.append(f"defaults{('.' + _path(issue.absolute_path)) if issue.absolute_path else ''}: {issue.message}")
    generalization = obj.get("generalization")
    if isinstance(generalization, dict) and isinstance(generalization.get("tests"), list):
        tests = generalization["tests"]
        counts = Counter(item.get("name") for item in tests if isinstance(item, dict))
        if generalization.get("verdict") == "general":
            for name in _GENERALIZATION_TESTS:
                if counts[name] != 1:
                    found.append(f"generalization.tests: {name!r} must appear exactly once for general verdict")
            if any(isinstance(item, dict) and item.get("passed") is not True for item in tests):
                found.append("generalization.tests: every test must pass for general verdict")
    if obj.get("class") == "not_reproducible" and obj.get("status") != "described":
        found.append("status: not_reproducible effects must be described")
    return found


def _editor_effects_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict) or not isinstance(obj.get("seen"), list):
        return []
    found: list[str] = []
    for index, item in enumerate(obj["seen"]):
        if not isinstance(item, dict):
            continue
        start = item.get("start_f")
        end = item.get("end_f")
        if isinstance(start, int) and isinstance(end, int) and end <= start:
            found.append(f"seen[{index}].end_f: must be greater than start_f")
    return found


def _apply_plan_errors(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return []
    found: list[str] = []
    keep = obj.get("keep")
    if isinstance(keep, list):
        previous_end: float | None = None
        for index, item in enumerate(keep):
            if not isinstance(item, dict):
                continue
            start = item.get("raw_start_s")
            end = item.get("raw_end_s")
            if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
                continue
            if end <= start:
                found.append(f"keep[{index}].raw_end_s: must be greater than raw_start_s")
            if previous_end is not None and start < previous_end - 1e-9:
                found.append(f"keep[{index}].raw_start_s: kept ranges must be in recording order without overlap")
            previous_end = end
    placements = obj.get("placements")
    if isinstance(placements, list):
        seen: set[str] = set()
        for index, item in enumerate(placements):
            if not isinstance(item, dict):
                continue
            item_id = item.get("id")
            if isinstance(item_id, str):
                if item_id in seen:
                    found.append(f"placements[{index}].id: must be unique")
                seen.add(item_id)
            at_f = item.get("at_f")
            until_f = item.get("until_f")
            if isinstance(at_f, int) and isinstance(until_f, int) and until_f <= at_f:
                found.append(f"placements[{index}].until_f: must be greater than at_f")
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
    elif name == "observations":
        found.extend(_observations_errors(obj))
    elif name == "learned-timeline":
        found.extend(_learned_timeline_errors(obj))
    elif name == "rules":
        found.extend(_rules_errors(obj))
    elif name == "editor":
        found.extend(_editor_errors(obj))
    elif name == "effect":
        found.extend(_effect_errors(obj))
    elif name == "editor-effects":
        found.extend(_editor_effects_errors(obj))
    elif name == "apply-plan":
        found.extend(_apply_plan_errors(obj))
    return sorted(set(found))


def check(obj: object, name: str) -> None:
    """Raise ``ValueError`` when *obj* does not satisfy the named schema."""
    found = errors(obj, name)
    if found:
        raise ValueError("\n".join(found[:10]))

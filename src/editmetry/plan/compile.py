"""Compile word-anchored edit plans into frame-exact renderer timelines."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from editmetry.paths import elements_dir as default_elements_dir
from editmetry.schema import errors as schema_errors

from . import anchors
from .validate import validate


FPS = 30
_EPS = 1e-8


def _rounded(value: float) -> float:
    return round(value + 0.0, 3)


def _cut_range(segment: dict, words: list[dict]) -> tuple[float, float]:
    first_i = int(segment["from"]["w"])
    last_i = int(segment["to"]["w"])
    first = words[first_i]
    last = words[last_i]
    requested_start = anchors.resolve(segment["from"], words)
    requested_end = anchors.resolve(segment["to"], words)

    # The start cut leads speech by two output frames.  A neighbouring word is
    # a hard barrier; within the remaining gap this is the deterministic silence
    # edge preferred by the experiment decision in the contract.
    if segment["from"].get("edge") == "start":
        start = min(requested_start, float(first["start_s"]) - 2 / FPS)
        if first_i:
            start = max(start, float(words[first_i - 1]["end_s"]))
        else:
            start = max(0.0, start)
    else:
        start = requested_start

    if segment["to"].get("edge") == "end":
        end = max(requested_end, float(last["end_s"]) + 3 / FPS)
        if last_i + 1 < len(words):
            end = min(end, float(words[last_i + 1]["start_s"]))
    else:
        end = requested_end
    return start, end


def _segments(plan: dict, words: list[dict], raw_info: dict) -> list[dict]:
    result: list[dict] = []
    cursor = 0
    source_end = float(raw_info["frames"]) / float(raw_info["fps"])
    for segment in plan["segments"]:
        raw_start, raw_end = _cut_range(segment, words)
        raw_start = max(0.0, raw_start)
        raw_end = min(source_end, raw_end)
        length = max(1, round((raw_end - raw_start) * FPS))
        # Rounding the duration to an integer output length is at most half a
        # frame away.  Preserve the chosen raw cut itself: deriving the raw end
        # back from the rounded length could move it into the next word.
        result.append(
            {
                "id": segment["id"],
                "raw_start_s": _rounded(raw_start),
                "raw_end_s": _rounded(raw_end),
                "out_start_f": cursor,
                "out_end_f": cursor + length,
                "_raw_start": raw_start,
                "_raw_end": raw_end,
            }
        )
        cursor += length
    return result


def _map(value: float, segments: list[dict], *, prefer_end: bool = False) -> int:
    matches = [
        segment
        for segment in segments
        if segment["_raw_start"] - _EPS <= value <= segment["_raw_end"] + _EPS
    ]
    if not matches:
        raise ValueError(f"raw time {value:.3f}s lies outside compiled segments")
    segment = matches[-1] if prefer_end else matches[0]
    offset = round((value - segment["_raw_start"]) * FPS)
    return min(segment["out_end_f"], max(segment["out_start_f"], segment["out_start_f"] + offset))


def _element(element_id: str, root: Path) -> dict:
    return json.loads((root / f"{element_id}.json").read_text(encoding="utf-8"))


def _params(action: dict, element: dict) -> dict:
    result: dict[str, Any] = {}
    for name, spec in element.get("params", {}).get("properties", {}).items():
        if name in action:
            result[name] = action[name]
        elif isinstance(spec, dict) and "default" in spec:
            result[name] = spec["default"]
    for name, value in action.items():
        if name != "type" and name not in result:
            result[name] = value
    return result


def _kept_words(words: list[dict], segments: list[dict]) -> list[dict]:
    kept: list[dict] = []
    for segment_i, segment in enumerate(segments):
        inside = [
            word
            for word in words
            if float(word["start_s"]) >= segment["_raw_start"] - _EPS
            and float(word["end_s"]) <= segment["_raw_end"] + _EPS
        ]
        for word in inside:
            start = _map(float(word["start_s"]), [segment])
            end = _map(float(word["end_s"]), [segment], prefer_end=True)
            kept.append(
                {
                    "word": word,
                    "segment_i": segment_i,
                    "start_f": start,
                    "end_f": max(start + 1, end),
                }
            )
    return kept


def _event_bounds(event: dict, words: list[dict], segments: list[dict]) -> tuple[int, int]:
    start = _map(anchors.resolve(event["at"], words), segments)
    if "until" not in event:
        return start, start + 1
    end = _map(anchors.resolve(event["until"], words), segments, prefer_end=True)
    return start, max(start + 1, end)


def _caption_groups(
    chunks: list[tuple[dict, dict, int, int]],
    active: list[tuple[dict, dict, int, int]],
    words: list[dict],
    segments: list[dict],
) -> list[dict]:
    kept = _kept_words(words, segments)
    drafts: list[dict] = []
    for event, params, range_start, range_end in chunks:
        selected = [item for item in kept if range_start <= item["start_f"] and item["end_f"] <= range_end]
        max_words = int(params.get("max_words", 3))
        current: list[dict] = []
        for item in selected:
            should_break = bool(
                current
                and (
                    item["segment_i"] != current[-1]["segment_i"]
                    or float(item["word"]["start_s"]) - float(current[-1]["word"]["end_s"]) > 0.3 + _EPS
                    or len(current) >= max_words
                )
            )
            if should_break:
                drafts.append({"items": current, "params": params})
                current = []
            current.append(item)
        if current:
            drafts.append({"items": current, "params": params})

    captions: list[dict] = []
    for draft in drafts:
        items = draft["items"]
        params = draft["params"]
        segment = segments[items[0]["segment_i"]]
        start = items[0]["start_f"]
        end = items[-1]["end_f"]
        word_entries = []
        for index, item in enumerate(items):
            word_start = item["start_f"] if index == 0 else word_entries[-1]["out_end_f"]
            word_end = items[index + 1]["start_f"] if index + 1 < len(items) else item["end_f"]
            word_entries.append(
                {
                    "w": int(item["word"]["i"]),
                    "text": item["word"]["text"],
                    "out_start_f": word_start,
                    "out_end_f": max(word_start + 1, word_end),
                }
            )
        active_match = next(
            (
                active_params
                for _active_event, active_params, active_start, active_end in active
                if active_start <= start and active_end >= end
            ),
            None,
        )
        captions.append(
            {
                "out_start_f": start,
                "out_end_f": end,
                "style": {
                    "case": params.get("case", "upper"),
                    "y_norm": params.get("y_norm", 0.72),
                    "active_word": active_match is not None,
                    "active_color": (active_match or {}).get("color", "#FFE14A"),
                },
                "words": word_entries,
                "_cut_start": segment["out_start_f"],
                "_cut_end": segment["out_end_f"],
            }
        )

    captions.sort(key=lambda caption: (caption["out_start_f"], caption["out_end_f"]))
    for index, caption in enumerate(captions):
        next_start = captions[index + 1]["out_start_f"] if index + 1 < len(captions) else caption["_cut_end"]
        limit = min(caption["_cut_end"], next_start)
        caption["out_end_f"] = min(limit, max(caption["out_end_f"], caption["out_start_f"] + 8))
        if caption["out_end_f"] - caption["out_start_f"] < 8:
            previous_end = captions[index - 1]["out_end_f"] if index else caption["_cut_start"]
            caption["out_start_f"] = max(previous_end, caption["out_end_f"] - 8)
        # Caption screen time may grow into silence; word ranges remain inside it.
        caption.pop("_cut_start")
        caption.pop("_cut_end")
    return captions


def compile(
    plan: dict,
    words: list[dict],
    raw_info: dict,
    elements_dir: str | Path | None = None,
) -> dict:
    """Compile a valid edit plan into an ``editmetry.timeline/v1`` object."""
    problems = validate(plan, words, elements_dir=elements_dir)
    if problems:
        raise ValueError("invalid edit plan:\n" + "\n".join(problems))
    root = Path(elements_dir) if elements_dir is not None else default_elements_dir()
    segments = _segments(plan, words, raw_info)
    output_frames = segments[-1]["out_end_f"]
    events: list[dict] = []
    chunks: list[tuple[dict, dict, int, int]] = []
    active: list[tuple[dict, dict, int, int]] = []
    for event in plan["events"]:
        element_id = event["action"]["type"]
        element = _element(element_id, root)
        params = _params(event["action"], element)
        start, end = _event_bounds(event, words, segments)
        end = min(output_frames, end)
        item = (event, params, start, end)
        if element_id == "caption_chunks":
            chunks.append(item)
        elif element_id == "caption_active_word":
            active.append(item)
        else:
            events.append(
                {
                    "id": event["id"],
                    "track": event["track"],
                    "type": element_id,
                    "out_start_f": start,
                    "out_end_f": max(start + 1, end),
                    "params": params,
                    "suggestion": event["suggestion"],
                }
            )

    timeline = {
        "schema": "editmetry.timeline/v1",
        "raw": {
            "path": raw_info["path"],
            "sha256": raw_info["sha256"],
            "fps": raw_info["fps"],
            "width": raw_info["width"],
            "height": raw_info["height"],
            "frames": raw_info["frames"],
            "has_audio": raw_info["has_audio"],
        },
        "output": {
            "width": plan["output"]["width"],
            "height": plan["output"]["height"],
            "fps": plan["output"]["fps"],
            "frames": output_frames,
        },
        "crop": {"mode": "center", "x_norm": 0.5},
        "segments": [
            {key: value for key, value in segment.items() if not key.startswith("_")}
            for segment in segments
        ],
        "events": events,
        "captions": _caption_groups(chunks, active, words, segments),
    }
    problems = schema_errors(timeline, "timeline")
    if problems:
        raise ValueError("compiled timeline is invalid:\n" + "\n".join(problems))
    return timeline

"""Deterministic rule-based edit planner."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from editclone.schema import errors as schema_errors
from editclone.voice import repeats

from .anchors import make
from .validate import validate


_NO_SPEECH = "no speech found / konuşma bulunamadı"


def _value(obj: dict, *path: str, default: Any = None) -> Any:
    value: Any = obj
    for part in path:
        if not isinstance(value, dict) or part not in value:
            return default
        value = value[part]
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return value


def _without_false_starts(words: list[dict], lang: str | None = None) -> list[dict]:
    """Drop earlier takes the retake finder is sure about (editclone.voice.repeats: the LAST take is kept, a deliberate
    no-pause repeat of one word such as "very very" is never cut, unsure candidates are left alone)."""
    plain = [{"w": str(word["text"]), "a": float(word["start_s"]), "b": float(word["end_s"])} for word in words]
    candidates, _kept = repeats.find(plain, None, lang)
    drop: set[int] = set()
    for retake in repeats.merge(candidates):
        if retake["confidence"] >= repeats.CUT_CONFIDENCE:
            drop.update(range(retake["i"], retake["j"]))
    return [word for index, word in enumerate(words) if index not in drop]


def _groups(words: list[dict], gap_limit: float) -> list[list[dict]]:
    groups: list[list[dict]] = []
    for word in words:
        if groups and float(word["start_s"]) - float(groups[-1][-1]["end_s"]) <= gap_limit:
            groups[-1].append(word)
        else:
            groups.append([word])
    return groups


def _trim_to_target(groups: list[list[dict]], target_s: float | None) -> list[list[dict]]:
    if target_s is None:
        return groups
    if target_s <= 0:
        raise ValueError("target_s must be positive")
    selected: list[list[dict]] = []
    used = 0.0
    for group in groups:
        partial: list[dict] = []
        for word in group:
            start = float((partial or group)[0]["start_s"])
            duration = float(word["end_s"]) - start
            # Compilation contributes at most five boundary frames per segment.
            estimate = duration + 5 / 30
            if used + estimate <= target_s + 1e-9 or not selected and not partial:
                partial.append(word)
            else:
                break
        if partial:
            selected.append(partial)
            used += float(partial[-1]["end_s"]) - float(partial[0]["start_s"]) + 5 / 30
        if len(partial) < len(group):
            break
    return selected


def _segment_duration(group: list[dict]) -> float:
    return float(group[-1]["end_s"]) - float(group[0]["start_s"]) + 5 / 30


def _zoom_group_indices(count: int, available: int) -> list[int]:
    if count <= 0 or available <= 0:
        return []
    count = min(count, available)
    if count == available:
        order = list(range(available))
    else:
        # A low-discrepancy integer walk gives deterministic, non-clockwork
        # spacing.  Sorting restores output order after selection.
        order = []
        cursor = 0
        steps = (2, 1, 3, 1)
        while len(order) < count:
            index = cursor % available
            if index not in order:
                order.append(index)
            cursor += steps[(len(order) - 1) % len(steps)]
            if len(order) < count and len(set(order)) == available:
                break
        if len(order) < count:
            order.extend(index for index in range(available) if index not in order)
    return sorted(order[:count])


def auto_plan(
    raw_measure: dict,
    words: list[dict],
    card: dict,
    target_s: float | None = None,
    lang: str | None = None,
) -> dict:
    """Create a deterministic edit plan without a language model. ``lang`` (e.g. "tr") sets how words are compared
    when earlier takes are dropped; default: the measured speech language."""
    if len(words) < 3:
        raise ValueError(_NO_SPEECH)
    gap_limit = max(0.25, float(_value(card, "pacing", "speech_gap_p90_s", default=0.25)))
    if lang is None:
        speech = raw_measure.get("speech")
        lang = speech.get("language") if isinstance(speech, dict) else None
    groups = _trim_to_target(_groups(_without_false_starts(words, lang), gap_limit), target_s)
    if sum(len(group) for group in groups) < 3:
        raise ValueError(_NO_SPEECH)

    source = raw_measure.get("source", {})
    segments = []
    for index, group in enumerate(groups, 1):
        segments.append(
            {
                "id": f"speech_{index}",
                "from": make(words, int(group[0]["i"]), "start"),
                "to": make(words, int(group[-1]["i"]), "end"),
                "reason": "Keep spoken content and remove the surrounding long pause.",
                "suggestion": False,
            }
        )

    duration = sum(_segment_duration(group) for group in groups)
    rate = max(0.0, float(_value(card, "motion", "zooms_per_10s", default=0.0)))
    zoom_count = min(len(groups), max(0, round(rate * duration / 10)))
    slow_share = min(1.0, max(0.0, float(_value(card, "motion", "slow_push_share", default=0.0))))
    slow_count = min(zoom_count, round(zoom_count * slow_share))
    zoom_scale = float(_value(card, "motion", "zoom_scale", default=1.12))
    zoom_scale = min(1.5, max(1.02, zoom_scale))
    events = []
    chosen = _zoom_group_indices(zoom_count, len(groups))
    slow_indices = set(chosen[-slow_count:]) if slow_count else set()
    for serial, group_i in enumerate(chosen, 1):
        group = groups[group_i]
        slow = group_i in slow_indices and _segment_duration(group) * 30 >= 30
        element_id = "slow_push" if slow else "punch_in"
        action: dict[str, Any] = {"type": element_id}
        if element_id == "punch_in":
            action["scale"] = zoom_scale
        events.append(
            {
                "id": f"motion_{serial}",
                "track": "video.transform",
                "at": make(words, int(group[0]["i"]), "start"),
                "until": make(words, int(group[-1]["i"]), "end"),
                "action": action,
                "style_rule": "motion.slow_push_share" if slow else "motion.zoom_scale",
                "reason": "Start a varied motion accent at a speech restart and hold it until the cut.",
                "confidence": 1.0,
                "suggestion": False,
            }
        )

    if bool(_value(card, "captions", "present", default=False)):
        first, last = groups[0][0], groups[-1][-1]
        max_words = min(5, max(1, round(float(_value(card, "captions", "words_per_group", default=3)))))
        caption_range = {
            "at": make(words, int(first["i"]), "start"),
            "until": make(words, int(last["i"]), "end"),
        }
        events.append(
            {
                "id": "captions",
                "track": "text.caption",
                **caption_range,
                "action": {
                    "type": "caption_chunks",
                    "max_words": max_words,
                    "case": _value(card, "captions", "case", default="upper") or "upper",
                },
                "style_rule": "captions.words_per_group",
                "reason": "Group all kept speech into readable caption chunks.",
                "confidence": 1.0,
                "suggestion": False,
            }
        )
        if bool(_value(card, "captions", "active_word", default=False)):
            events.append(
                {
                    "id": "caption_active",
                    "track": "text.caption",
                    **caption_range,
                    "action": {"type": "caption_active_word"},
                    "style_rule": "captions.active_word",
                    "reason": "Highlight the currently spoken word because the style card requests it.",
                    "confidence": 1.0,
                    "suggestion": False,
                }
            )

    plan = {
        "schema": "editmetry.edit-plan/v1",
        "source": {
            "raw_path": source["path"],
            "raw_sha256": source["sha256"],
            "words_file": raw_measure.get("words_file") or "words.json",
            "style_card": card.get("name", "unnamed-style"),
            "planner": "auto",
        },
        "output": {
            "width": 1080,
            "height": 1920,
            "fps": 30,
            **({"target_s": target_s} if target_s is not None else {}),
        },
        "segments": segments,
        "events": events,
    }
    problems = validate(plan, words)
    if problems:
        raise ValueError("auto planner produced an invalid plan:\n" + "\n".join(problems))
    return plan


def main(args: Any) -> int:
    """CLI entry point for ``editclone plan``."""
    output = Path(args.out)
    if not args.auto:
        print(
            "A model writes the plan; use the planning skill, or pass --auto. / "
            "Planı model yazar; planlama becerisini kullanın veya --auto verin.",
            file=sys.stderr,
        )
        return 2
    try:
        measure_path = Path(args.raw_measure_json)
        raw_measure = json.loads(measure_path.read_text(encoding="utf-8"))
        card = json.loads(Path(args.style_card_json).read_text(encoding="utf-8"))
        for document, name in ((raw_measure, "measure"), (card, "style-card")):
            problems = schema_errors(document, name)
            if problems:
                raise ValueError("; ".join(problems))
        words_name = raw_measure.get("words_file")
        if not isinstance(words_name, str):
            raise ValueError(_NO_SPEECH)
        words_path = Path(words_name)
        if not words_path.is_absolute():
            words_path = measure_path.parent / words_path
        words_doc = json.loads(words_path.read_text(encoding="utf-8"))
        problems = schema_errors(words_doc, "words")
        if problems:
            raise ValueError("; ".join(problems))
        words = words_doc["words"]
        plan = auto_plan(raw_measure, words, card, target_s=args.target_seconds, lang=words_doc.get("language"))
        try:
            plan["source"]["words_file"] = os.path.relpath(words_path.resolve(), output.parent.resolve())
        except ValueError:
            plan["source"]["words_file"] = str(words_path.resolve())
        problems = schema_errors(plan, "edit-plan")
        if problems:
            raise ValueError("; ".join(problems))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(plan, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    except (OSError, KeyError, TypeError, json.JSONDecodeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0

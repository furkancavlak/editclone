"""Apply plans (editmetry.apply-plan/v1): time map, word anchors, parameter references and owner overrides.

Everything here is pure: no video is read. See docs/contracts.md section 23.
"""
from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from editclone.schema import errors as schema_errors

_PUNCT = re.compile(r"[\s\.,;:!?\"'“”‘’()\[\]…-]+$")


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def load_plan(path: str | Path) -> dict[str, Any]:
    """Read and schema-check an apply plan; relative paths in it are resolved against the plan's folder."""
    plan_path = Path(path)
    plan = read_json(plan_path)
    problems = schema_errors(plan, "apply-plan")
    if problems:
        raise ValueError("invalid apply plan: " + "; ".join(problems[:5]))
    base = plan_path.resolve().parent

    def resolve(value: str | None) -> str | None:
        if value is None:
            return None
        candidate = Path(value).expanduser()
        return str(candidate if candidate.is_absolute() else base / candidate)

    plan = copy.deepcopy(plan)
    plan["recording"]["path"] = resolve(plan["recording"]["path"])
    plan["recording"]["words"] = resolve(plan["recording"].get("words"))
    for item in plan.get("sfx", []):
        item["path"] = resolve(item["path"])
    for key in ("library", "overrides"):
        if plan.get(key):
            plan[key] = resolve(plan[key])
    return plan


@dataclass(frozen=True)
class Range:
    raw_start_s: float
    raw_end_s: float
    out_start_f: int
    out_end_f: int


class TimeMap:
    """Kept ranges of the recording laid end to end on the output timeline.

    Output frame f of range k shows recording time raw_start_s + (f - out_start_f) / fps. A range contributes
    round((raw_end_s - raw_start_s) * fps) output frames.
    """

    def __init__(self, keep: list[dict], fps: int, frames: int | None = None):
        if not keep:
            raise ValueError("keep must hold at least one range")
        self.fps = int(fps)
        ranges: list[Range] = []
        out = 0
        for index, item in enumerate(keep):
            start, end = float(item["raw_start_s"]), float(item["raw_end_s"])
            if end <= start:
                raise ValueError(f"keep[{index}]: raw_end_s must be greater than raw_start_s")
            if ranges and start < ranges[-1].raw_end_s - 1e-9:
                raise ValueError(f"keep[{index}]: kept ranges must be in recording order without overlap")
            count = int(round((end - start) * self.fps))
            if count < 1:
                raise ValueError(f"keep[{index}]: range is shorter than one output frame")
            ranges.append(Range(start, end, out, out + count))
            out += count
        if frames is not None:
            if frames > out:
                raise ValueError(f"output.frames {frames} exceeds the kept material ({out} frames)")
            trimmed: list[Range] = []
            for item in ranges:
                if item.out_start_f >= frames:
                    break
                trimmed.append(Range(item.raw_start_s, item.raw_end_s, item.out_start_f, min(item.out_end_f, frames)))
            ranges, out = trimmed, frames
        self.ranges = ranges
        self.frames = out

    def range_of(self, f: int) -> Range:
        if not 0 <= f < self.frames:
            raise ValueError(f"output frame {f} is outside 0..{self.frames - 1}")
        for item in self.ranges:
            if item.out_start_f <= f < item.out_end_f:
                return item
        raise ValueError(f"output frame {f} is not covered")  # pragma: no cover - ranges tile the output

    def raw_time(self, f: int) -> float:
        item = self.range_of(f)
        return item.raw_start_s + (f - item.out_start_f) / self.fps

    def raw_frame(self, f: int, raw_fps: float) -> int:
        """Sample and hold: the recording frame on screen at that instant (no blending)."""
        return int(math.floor(self.raw_time(f) * raw_fps + 1e-6))

    def out_time(self, raw_t: float) -> float | None:
        """Output seconds for a recording time, or None when that time was removed."""
        for item in self.ranges:
            end = item.raw_start_s + (item.out_end_f - item.out_start_f) / self.fps
            if item.raw_start_s - 1e-9 <= raw_t < end + 1e-9:
                return item.out_start_f / self.fps + (raw_t - item.raw_start_s)
        return None

    def word_time(self, start_s: float, end_s: float, edge: str = "start") -> float | None:
        """Output seconds of a word's start (or end). A word whose start (end) was cut away but whose middle was kept is
        anchored on its first (last) kept instant, as the caption shows it; None only when nothing of the word is kept."""
        raw_t = end_s if edge == "end" else start_s
        out_t = self.out_time(raw_t)
        if out_t is not None:
            return out_t
        kept = []
        for item in self.ranges:
            end = item.raw_start_s + (item.out_end_f - item.out_start_f) / self.fps
            lo, hi = max(start_s, item.raw_start_s), min(end_s, end)
            if hi - lo > 1e-6:
                kept.append((item.out_start_f / self.fps + (lo - item.raw_start_s), item.out_start_f / self.fps + (hi - item.raw_start_s)))
        if not kept:
            return None
        return kept[-1][1] - 1.0 / self.fps if edge == "end" else kept[0][0]

    def to_json(self) -> list[dict]:
        return [{"raw_start_s": round(r.raw_start_s, 6), "raw_end_s": round(r.raw_start_s + (r.out_end_f - r.out_start_f) / self.fps, 6),
                 "out_start_f": r.out_start_f, "out_end_f": r.out_end_f} for r in self.ranges]


def load_words(path: str | None) -> list[dict]:
    if not path:
        return []
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    words = doc["words"] if isinstance(doc, dict) else doc
    if not isinstance(words, list):
        raise ValueError(f"words file has no word list: {path}")
    return words


def words_on_output(words: list[dict], tm: TimeMap) -> list[dict]:
    """Recording words moved onto the output timeline (seconds, 3 decimals). Words that were cut away are dropped;
    a word cut in half keeps its kept part. `i` stays the index in the recording's words.json."""
    found: list[dict] = []
    for index, word in enumerate(words):
        start, end = float(word["start_s"]), float(word["end_s"])
        out_start, out_end = tm.out_time(start), tm.out_time(end)
        if out_start is None and out_end is None:
            continue
        if out_start is None:  # the word's beginning was cut away: it starts where its range starts
            out_start = max(r.out_start_f / tm.fps for r in tm.ranges if r.out_start_f / tm.fps <= out_end)
        if out_end is None:  # the word's end was cut away: it ends where its range ends
            out_end = min(r.out_end_f / tm.fps for r in tm.ranges if r.out_end_f / tm.fps >= out_start)
        entry = {"i": int(word.get("i", index)), "text": word["text"], "start_s": round(out_start, 3), "end_s": round(out_end, 3)}
        if "prob" in word:
            entry["prob"] = word["prob"]
        found.append(entry)
    return found


def _bare(text: str) -> str:
    return _PUNCT.sub("", str(text).strip()).casefold()


def word_frame(ref: dict, words: list[dict], tm: TimeMap, where: str) -> int:
    """Output frame of a word anchor {w, edge, text?, offset_f?}."""
    index = int(ref["w"])
    if not 0 <= index < len(words):
        raise ValueError(f"{where}.w: word {index} does not exist")
    word = words[index]
    if "text" in ref and _bare(ref["text"]) != _bare(word["text"]):
        raise ValueError(f"{where}.text: {ref['text']!r} does not match word {index} {word['text']!r}")
    out_t = tm.word_time(float(word["start_s"]), float(word["end_s"]), ref.get("edge", "start"))
    if out_t is None:
        raise ValueError(f"{where}: word {index} {word['text']!r} lies in material that was cut away")
    frame = int(round(out_t * tm.fps)) + int(ref.get("offset_f", 0))
    if not 0 <= frame < tm.frames:
        raise ValueError(f"{where}: resolves to frame {frame}, outside the output")
    return frame


def resolve_refs(value: Any, words: list[dict], tm: TimeMap, where: str) -> Any:
    """Replace every {"$word": i, "edge"?: "start"|"end"} inside parameters by output seconds."""
    if isinstance(value, dict):
        if "$word" in value and set(value) <= {"$word", "edge"}:
            index = int(value["$word"])
            if not 0 <= index < len(words):
                raise ValueError(f"{where}: word {index} does not exist")
            out_t = tm.word_time(float(words[index]["start_s"]), float(words[index]["end_s"]), value.get("edge", "start"))
            if out_t is None:
                raise ValueError(f"{where}: word {index} lies in material that was cut away")
            return round(out_t, 6)
        return {key: resolve_refs(child, words, tm, f"{where}.{key}") for key, child in value.items()}
    if isinstance(value, list):
        return [resolve_refs(child, words, tm, f"{where}[{i}]") for i, child in enumerate(value)]
    return value


def deep_merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in extra.items():
        out[key] = deep_merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else copy.deepcopy(value)
    return out


def set_path(target: dict, dotted: str, value: Any) -> None:
    """Set target[a][b][0][c] for the dotted path "a.b.0.c" (list indices are numbers)."""
    parts = dotted.split(".")
    node: Any = target
    for depth, part in enumerate(parts):
        last = depth == len(parts) - 1
        if isinstance(node, list):
            if not part.isdigit() or int(part) >= len(node):
                raise ValueError(f"set {dotted!r}: list index {part!r} does not exist")
            if last:
                node[int(part)] = copy.deepcopy(value)
                return
            node = node[int(part)]
        elif isinstance(node, dict):
            if last:
                node[part] = copy.deepcopy(value)
                return
            if part not in node or not isinstance(node[part], (dict, list)):
                node[part] = {}
            node = node[part]
        else:
            raise ValueError(f"set {dotted!r}: {part!r} is not inside an object or list")


def apply_set(target: dict, assignments: dict | None) -> dict:
    for dotted, value in (assignments or {}).items():
        set_path(target, dotted, value)
    return target


def load_overrides(plan: dict, library: Path) -> tuple[dict | None, str | None]:
    """Owner overrides: the plan's explicit file, else library/editors/<editor>/overrides.json when it exists."""
    path: Path | None = None
    if plan.get("overrides"):
        path = Path(plan["overrides"])
        if not path.is_file():
            raise ValueError(f"overrides file does not exist: {path}")
    elif plan.get("editor"):
        from editclone.library.profile import resolve_editor

        candidate = library / "editors" / resolve_editor(library, plan["editor"]) / "overrides.json"
        path = candidate if candidate.is_file() else None
    if path is None:
        return None, None
    doc = read_json(path)
    problems = schema_errors(doc, "overrides")
    if problems:
        raise ValueError("invalid overrides: " + "; ".join(problems[:5]))
    return doc, path.name


def overrides_for(doc: dict | None, placement: dict) -> list[dict]:
    """Override entries for this placement: same effect, and applies_to (if given) names its id or params.direction."""
    if not doc:
        return []
    found = []
    direction = placement.get("params", {}).get("direction")
    for item in doc.get("overrides", []):
        if item.get("effect") != placement["effect"]:
            continue
        targets = item.get("applies_to")
        if targets and placement["id"] not in targets and direction not in targets:
            continue
        found.append(item)
    return found

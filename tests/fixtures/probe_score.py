"""Score watcher observations against ``probe.truth.json``.

Compatibility is deliberately small and explicit: zoom->zoom; pan->pan/shake;
caption_style->caption_style/text_in/text_out; cut->cut; transition->transition
or cut; color->color or transition; graphic->graphic or layer.  ``effect`` and
``other`` observations are compatible with every truth kind, but successful
matches are counted separately as vague.
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any


COMPATIBLE = {
    "zoom": {"zoom"},
    "pan": {"pan", "shake"},
    "caption_style": {"caption_style", "text_in", "text_out"},
    "cut": {"cut"},
    "transition": {"transition", "cut"},
    "color": {"color", "transition"},
    "graphic": {"graphic", "layer"},
}
VAGUE = {"effect", "other"}


def _overlap(left: dict[str, Any], right: dict[str, Any]) -> int:
    return max(0, min(int(left["end_f"]), int(right["end_f"])) - max(int(left["start_f"]), int(right["start_f"])))


def _compatible(truth: dict[str, Any], observed: dict[str, Any]) -> bool:
    observed_kind = observed.get("kind")
    return observed_kind in VAGUE or observed_kind in COMPATIBLE.get(str(truth.get("kind")), {truth.get("kind")})


def _qualifies(truth: dict[str, Any], observed: dict[str, Any]) -> bool:
    start_close = abs(int(observed["start_f"]) - int(truth["start_f"])) <= 3
    truth_length = max(1, int(truth["end_f"]) - int(truth["start_f"]))
    return start_close or _overlap(truth, observed) * 2 >= truth_length


def _magnitude_family(event: dict[str, Any]) -> str | None:
    what = str(event.get("what", "")).lower()
    if event.get("kind") == "zoom":
        return "scale"
    if event.get("kind") in {"pan", "shake"}:
        return "shift"
    if event.get("kind") == "caption_style" and what.startswith("text move"):
        return "text_move"
    if event.get("kind") == "caption_style" and "shadow" in what:
        return "shadow"
    return None


def _inside_still(event: dict[str, Any], still: list[list[int]]) -> bool:
    start = int(event["start_f"])
    end = int(event["end_f"])
    return any(int(left) <= start and end <= int(right) for left, right in still)


def score(timeline: dict[str, Any], truth: dict[str, Any]) -> dict[str, Any]:
    """Return deterministic catch, timing and false-positive metrics."""
    truth_events = list(truth.get("events", []))
    observations = list(timeline.get("events", []))
    for label, events in (("truth", truth_events), ("timeline", observations)):
        for index, event in enumerate(events):
            if not isinstance(event, dict) or not all(key in event for key in ("kind", "start_f", "end_f")):
                raise ValueError(f"{label} event {index} is missing kind/start_f/end_f")
            if int(event["end_f"]) <= int(event["start_f"]):
                raise ValueError(f"{label} event {index} has an empty range")

    candidates: list[tuple[int, int, int, int, int]] = []
    for truth_i, expected in enumerate(truth_events):
        for observed_i, observed in enumerate(observations):
            if _compatible(expected, observed) and _qualifies(expected, observed):
                vague = 1 if observed.get("kind") in VAGUE else 0
                error = abs(int(observed["start_f"]) - int(expected["start_f"]))
                candidates.append((vague, error, -_overlap(expected, observed), truth_i, observed_i))
    candidates.sort()

    matched_truth: dict[int, int] = {}
    matched_observed: set[int] = set()
    for _vague, _error, _negative_overlap, truth_i, observed_i in candidates:
        if truth_i not in matched_truth and observed_i not in matched_observed:
            matched_truth[truth_i] = observed_i
            matched_observed.add(observed_i)

    errors = [
        abs(int(observations[observed_i]["start_f"]) - int(truth_events[truth_i]["start_f"]))
        for truth_i, observed_i in matched_truth.items()
    ]
    vague_matches = sum(
        observations[observed_i].get("kind") in VAGUE
        for observed_i in matched_truth.values()
    )
    inventions = 0
    unmatched = 0
    still = list(truth.get("still", []))
    for observed_i, observed in enumerate(observations):
        if observed_i in matched_observed:
            continue
        if _inside_still(observed, still):
            inventions += 1
        else:
            unmatched += 1

    kinds = sorted({str(event["kind"]) for event in truth_events})
    by_kind = []
    for kind in kinds:
        indexes = [index for index, event in enumerate(truth_events) if event["kind"] == kind]
        caught = sum(index in matched_truth for index in indexes)
        by_kind.append({"kind": kind, "caught": caught, "total": len(indexes), "rate": caught / len(indexes)})

    magnitude_groups: dict[tuple[str, float], list[int]] = {}
    for index, event in enumerate(truth_events):
        family = _magnitude_family(event)
        if family is not None and "magnitude_px" in event:
            key = (family, float(event["magnitude_px"]))
            magnitude_groups.setdefault(key, []).append(index)
    by_magnitude = []
    for (family, magnitude), indexes in sorted(magnitude_groups.items()):
        caught = sum(index in matched_truth for index in indexes)
        by_magnitude.append(
            {"family": family, "magnitude_px": magnitude, "caught": caught, "total": len(indexes), "rate": caught / len(indexes)}
        )

    smallest_caught: dict[str, float | None] = {}
    for family in ("scale", "shift", "text_move", "shadow"):
        caught_sizes = [
            float(event["magnitude_px"])
            for index, event in enumerate(truth_events)
            if index in matched_truth and _magnitude_family(event) == family and "magnitude_px" in event
        ]
        smallest_caught[family] = min(caught_sizes) if caught_sizes else None

    caught_total = len(matched_truth)
    total = len(truth_events)
    return {
        "summary": {
            "caught": caught_total,
            "total": total,
            "rate": caught_total / total if total else 1.0,
            "median_start_error_f": float(statistics.median(errors)) if errors else None,
            "worst_start_error_f": max(errors) if errors else None,
            "inventions": inventions,
            "unmatched": unmatched,
            "vague_matches": int(vague_matches),
        },
        "by_kind": by_kind,
        "by_magnitude": by_magnitude,
        "smallest_caught_px": smallest_caught,
    }


def _read_timeline(path: Path) -> dict[str, Any]:
    if path.is_file():
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError(f"timeline is not an object: {path}")
        return document
    if not path.is_dir():
        raise ValueError(f"timeline path does not exist: {path}")
    events: list[dict[str, Any]] = []
    files = sorted(path.glob("*.json"))
    if not files:
        raise ValueError(f"observation folder has no JSON files: {path}")
    for file in files:
        document = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(document, dict) or not isinstance(document.get("events"), list):
            raise ValueError(f"observation file has no events list: {file}")
        events.extend(document["events"])
    return {"events": events}


def _table(result: dict[str, Any]) -> str:
    rows: list[tuple[str, str, int, int, str]] = []
    for item in result["by_kind"]:
        rows.append(("kind", item["kind"], item["caught"], item["total"], f"{item['rate'] * 100:.1f}%"))
    for item in result["by_magnitude"]:
        label = f"{item['family']} {item['magnitude_px']:g}px"
        rows.append(("magnitude", label, item["caught"], item["total"], f"{item['rate'] * 100:.1f}%"))
    widths = [len("group"), len("row"), len("caught"), len("total"), len("rate")]
    for row in rows:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(str(value)))
    header = ("group", "row", "caught", "total", "rate")
    lines = ["  ".join(str(value).ljust(widths[index]) for index, value in enumerate(header))]
    lines.append("  ".join("-" * width for width in widths))
    lines.extend("  ".join(str(value).ljust(widths[index]) for index, value in enumerate(row)) for row in rows)
    summary = result["summary"]
    lines.append(
        "summary: "
        f"{summary['caught']}/{summary['total']} caught; "
        f"median/worst start error {summary['median_start_error_f']}/{summary['worst_start_error_f']} f; "
        f"inventions {summary['inventions']}; unmatched {summary['unmatched']}; vague {summary['vague_matches']}"
    )
    smallest = result["smallest_caught_px"]
    lines.append("smallest caught (px): " + ", ".join(f"{key}={value}" for key, value in smallest.items()))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Score watcher observations against probe truth.")
    parser.add_argument("timeline", type=Path, help="learned timeline JSON or folder of observation JSON files")
    parser.add_argument("truth", type=Path, help="probe.truth.json")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()
    try:
        timeline = _read_timeline(args.timeline)
        truth = json.loads(args.truth.read_text(encoding="utf-8"))
        if not isinstance(truth, dict):
            raise ValueError("truth is not an object")
        result = score(timeline, truth)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        parser.error(str(error))
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print(_table(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

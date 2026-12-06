"""Compute and compare the eight quality measures from ``measure.json`` data."""
from __future__ import annotations

from statistics import median
from typing import Iterable


METRIC_IDS = (
    "cuts_per_10s",
    "shot_len_median",
    "zooms_per_10s",
    "zoom_scale_median",
    "caption_words_per_group",
    "caption_coverage",
    "sfx_per_10s",
    "speech_gap_p90",
)

FLOORS: dict[str, float] = {
    "cuts_per_10s": 0.3,
    "shot_len_median": 0.2,
    "zooms_per_10s": 0.3,
    "zoom_scale_median": 0.02,
    "caption_words_per_group": 0.4,
    "caption_coverage": 0.05,
    "sfx_per_10s": 0.3,
    "speech_gap_p90": 0.05,
}

UNITS = {
    "cuts_per_10s": "1/10 s",
    "shot_len_median": "s",
    "zooms_per_10s": "1/10 s",
    "zoom_scale_median": "×",
    "caption_words_per_group": "words",
    "caption_coverage": "0..1",
    "sfx_per_10s": "1/10 s",
    "speech_gap_p90": "s",
}

_ZOOM_KINDS = {"punch_in", "slow_push", "pull_out"}

# A median over an empty list is None. For these two, None on BOTH sides means "none found on either side" (the counts
# zooms_per_10s / caption groups were measured and are zero), which is agreement. For every other measure None means
# "not measured" (no speech, no shots), and two unmeasured values are not evidence that the edit matches.
_NONE_MEANS_NONE_FOUND = {"zoom_scale_median", "caption_words_per_group"}


def _percentile(values: Iterable[float], fraction: float) -> float | None:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def _duration(measure: dict) -> float:
    source = measure.get("source") or {}
    return max(0.0, float(source.get("duration_s") or 0.0))


def _caption_duration_s(measure: dict) -> float:
    source = measure.get("source") or {}
    fps = float(source.get("fps") or 0.0)
    if fps <= 0:
        return 0.0
    intervals = sorted(
        (int(group["start_f"]), int(group["end_f"]))
        for group in measure.get("caption_groups", [])
        if int(group.get("end_f", 0)) > int(group.get("start_f", 0))
    )
    if not intervals:
        return 0.0
    covered = 0
    start, end = intervals[0]
    for next_start, next_end in intervals[1:]:
        if next_start <= end:
            end = max(end, next_end)
        else:
            covered += end - start
            start, end = next_start, next_end
    covered += end - start
    return covered / fps


def metrics(measure: dict) -> dict[str, float | None]:
    """Return the contract's eight measures in their canonical order."""
    duration = _duration(measure)
    shots = measure.get("shots", [])
    source = measure.get("source") or {}
    fps = float(source.get("fps") or 0.0)
    motion = [entry for entry in measure.get("motion", []) if entry.get("kind") in _ZOOM_KINDS]
    caption_groups = measure.get("caption_groups", [])
    audio = measure.get("audio")
    speech = measure.get("speech")

    shot_lengths = [
        (float(shot["end_f"]) - float(shot["start_f"])) / fps
        for shot in shots
        if fps > 0 and float(shot.get("end_f", 0)) > float(shot.get("start_f", 0))
    ]
    zoom_scales = [max(float(entry["scale_from"]), float(entry["scale_to"])) for entry in motion]
    caption_words = [float(group["n_words"]) for group in caption_groups]
    sfx = [] if not isinstance(audio, dict) else [
        item for item in audio.get("sfx_candidates", []) if float(item.get("strength", 0.0)) >= 0.5
    ]
    silence_lengths = [] if not isinstance(speech, dict) else [
        max(0.0, float(item["end_s"]) - float(item["start_s"]))
        for item in speech.get("silences", [])
    ]

    spoken_s = 0.0 if not isinstance(speech, dict) else float(speech.get("spoken_s") or 0.0)
    caption_coverage = None
    if isinstance(speech, dict) and spoken_s > 0:
        caption_coverage = min(1.0, _caption_duration_s(measure) / spoken_s)

    rate = 10.0 / duration if duration > 0 else 0.0
    return {
        "cuts_per_10s": max(0, len(shots) - 1) * rate,
        "shot_len_median": median(shot_lengths) if shot_lengths else None,
        "zooms_per_10s": len(motion) * rate,
        "zoom_scale_median": median(zoom_scales) if zoom_scales else None,
        "caption_words_per_group": median(caption_words) if caption_words else None,
        "caption_coverage": caption_coverage,
        "sfx_per_10s": len(sfx) * rate,
        "speech_gap_p90": _percentile(silence_lengths, 0.9),
    }


def _metric_confidence(measure: dict, metric_id: str) -> float:
    shots = measure.get("shots", [])
    zooms = [entry for entry in measure.get("motion", []) if entry.get("kind") in _ZOOM_KINDS]
    groups = measure.get("caption_groups", [])
    if metric_id in {"cuts_per_10s", "shot_len_median"}:
        observations = shots
    elif metric_id in {"zooms_per_10s", "zoom_scale_median"}:
        observations = zooms
    elif metric_id in {"caption_words_per_group", "caption_coverage"}:
        observations = groups
    elif metric_id == "sfx_per_10s":
        audio = measure.get("audio") or {}
        strengths = [
            float(item.get("strength", 0.0))
            for item in audio.get("sfx_candidates", [])
            if float(item.get("strength", 0.0)) >= 0.5
        ]
        return sum(strengths) / len(strengths) if strengths else 0.0
    else:
        speech = measure.get("speech") or {}
        observations = speech.get("silences", [])
    confidences = [float(item.get("conf", 1.0)) for item in observations]
    return sum(confidences) / len(confidences) if confidences else 0.0


def not_measured(items: list[dict]) -> list[str]:
    """ids of compared measures that are out of range only because one or both sides were not measured"""
    return [item["id"] for item in items if not item["in_range"] and (item["ref"] is None or item["out"] is None)]


def compare(ref: dict, out: dict, tolerances: dict[str, float]) -> list[dict]:
    """Compare two measure documents using per-metric absolute tolerances. A value missing on one side is out of range;
    missing on both sides is out of range too, except for medians whose count is zero on both sides."""
    ref_values = metrics(ref)
    out_values = metrics(out)
    result = []
    for metric_id in METRIC_IDS:
        ref_value = ref_values[metric_id]
        out_value = out_values[metric_id]
        tolerance = max(float(tolerances.get(metric_id, FLOORS[metric_id])), FLOORS[metric_id])
        if ref_value is None or out_value is None:
            in_range = ref_value is None and out_value is None and metric_id in _NONE_MEANS_NONE_FOUND
        else:
            in_range = abs(ref_value - out_value) <= tolerance + 1e-12
        result.append(
            {
                "id": metric_id,
                "ref": ref_value,
                "out": out_value,
                "tolerance": tolerance,
                "in_range": in_range,
                "unit": UNITS[metric_id],
                "confidence": min(_metric_confidence(ref, metric_id), _metric_confidence(out, metric_id)),
            }
        )
    return result

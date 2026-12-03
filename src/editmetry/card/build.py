"""Build a portable style card from one measured reference video."""
from __future__ import annotations

import json
import sys
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Iterable

from editmetry import schema
from editmetry.check.compare import metrics


_ZOOM_KINDS = {"punch_in", "slow_push", "pull_out"}


def _percentile(values: Iterable[float], fraction: float) -> float:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def _confidence(observations: list[dict]) -> float:
    if not observations:
        return 0.0
    mean_conf = sum(float(item.get("conf", 1.0)) for item in observations) / len(observations)
    return min(1.0, len(observations) / 8.0) * mean_conf


def _measured(value: object, observations: list[dict], method: str) -> dict:
    return {
        "value": value,
        "n": len(observations),
        "confidence": _confidence(observations),
        "method": method,
    }


def _global(value: object, n: int, method: str, confidence: float = 1.0) -> dict:
    return {
        "value": value,
        "n": n,
        "confidence": min(1.0, n / 8.0) * confidence if n else 0.0,
        "method": method,
    }


def _single_event_rule(value: float, observations: list[dict], method: str) -> dict:
    if len(observations) == 1:
        return _global(0.0, 0, "insufficient observations")
    return _measured(value, observations, method)


def _caption_case(caption_text: list[dict]) -> str | None:
    samples = [str(item["text"]) for item in caption_text if item.get("text")]
    if not samples:
        return None
    letters = "".join(samples)
    return "upper" if letters.upper() == letters else "mixed"


def build_card(measure: dict, name: str | None = None) -> dict:
    """Build and validate a style card.

    Observation confidence is ``min(1, n / 8) * mean(conf)`` so a small
    sample cannot look as certain as a repeated pattern. A lone event is kept
    as an example and suppressed from event-derived rules.
    """
    schema.check(measure, "measure")
    source = measure["source"]
    duration = float(source["duration_s"])
    fps = float(source["fps"])
    values = metrics(measure)
    shots = list(measure.get("shots", []))
    cuts = shots[1:]
    zooms = [item for item in measure.get("motion", []) if item.get("kind") in _ZOOM_KINDS]
    punches = [item for item in zooms if item.get("kind") == "punch_in"]
    caption_groups = list(measure.get("caption_groups", []))
    caption_text = [item for item in measure.get("text", []) if item.get("kind") == "caption"]
    audio = measure.get("audio") or {}
    sfx = [
        item for item in audio.get("sfx_candidates", []) if float(item.get("strength", 0.0)) >= 0.5
    ]
    speech = measure.get("speech") or {}
    silences = list(speech.get("silences", []))

    shot_lengths = [(item["end_f"] - item["start_f"]) / fps for item in shots]
    zoom_scales = [max(float(item["scale_from"]), float(item["scale_to"])) for item in zooms]
    punch_lengths = [float(item["end_f"] - item["start_f"]) for item in punches]
    boxes = [item["box_norm"] for item in caption_text]
    median_box = [median([float(box[index]) for box in boxes]) for index in range(4)] if boxes else [0.0] * 4
    word_count = int(round(float(speech.get("wps") or 0.0) * float(speech.get("spoken_s") or 0.0)))
    cut_times = [float(item["start_f"]) / fps for item in cuts]
    sfx_times = [float(item["t_s"]) for item in sfx]
    hits_on_cuts = sum(any(abs(hit - cut) <= 0.080 for hit in sfx_times) for cut in cut_times)

    examples = []
    if len(zooms) == 1:
        examples.append(
            {"t_s": float(zooms[0]["start_f"]) / fps, "kind": "zoom", "note": "Single observed zoom."}
        )
    elif len(punches) == 1:
        examples.append(
            {
                "t_s": float(punches[0]["start_f"]) / fps,
                "kind": "punch_in",
                "note": "Single observed punch-in.",
            }
        )
    if len(sfx) == 1:
        examples.append({"t_s": float(sfx[0]["t_s"]), "kind": "sfx_hit", "note": "Single observed sound hit."})

    zoom_rate = float(values["zooms_per_10s"] or 0.0)
    zoom_scale = median(zoom_scales) if zoom_scales else 0.0
    punch_frames = median(punch_lengths) if punch_lengths else 0.0
    slow_share = sum(item.get("kind") == "slow_push" for item in zooms) / len(zooms) if zooms else 0.0

    card = {
        "schema": "editmetry.style-card/v1",
        "name": name or f"style-{source['sha256'][:8]}",
        "source": {"sha256": source["sha256"], "duration_s": duration},
        "created": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "pacing": {
            "cuts_per_10s": _measured(float(values["cuts_per_10s"] or 0.0), cuts, "cut count per duration"),
            "shot_len_s": {
                **_measured(median(shot_lengths) if shot_lengths else 0.0, shots, "shot length median"),
                "p10": _percentile(shot_lengths, 0.1),
                "p90": _percentile(shot_lengths, 0.9),
            },
            "speech_gap_p90_s": _measured(float(values["speech_gap_p90"] or 0.0), silences, "silence duration p90"),
            "wps": _global(float(speech.get("wps") or 0.0), word_count, "speech words per spoken second"),
        },
        "motion": {
            "zooms_per_10s": _single_event_rule(zoom_rate, zooms, "zoom count per duration"),
            "zoom_scale": _single_event_rule(float(zoom_scale), zooms, "zoom scale median"),
            "punch_in_frames": _single_event_rule(float(punch_frames), punches, "punch-in length median"),
            "slow_push_share": _single_event_rule(float(slow_share), zooms, "slow-push share"),
        },
        "captions": {
            "present": _measured(bool(caption_groups), caption_groups, "matched caption groups present"),
            "words_per_group": _measured(
                median([item["n_words"] for item in caption_groups]) if caption_groups else 0.0,
                caption_groups,
                "caption group word-count median",
            ),
            "coverage": _measured(float(values["caption_coverage"] or 0.0), caption_groups, "caption time over spoken time"),
            "box_norm": _measured(median_box, caption_text, "component-wise median caption box"),
            "active_word": _global(None, 0, "not measured"),
            "case": _measured(_caption_case(caption_text), caption_text, "derived caption case"),
        },
        "sound": {
            "sfx_per_10s": _single_event_rule(float(values["sfx_per_10s"] or 0.0), sfx, "sound-hit count per duration"),
            "sfx_on_cut_share": _measured(hits_on_cuts / len(cuts) if cuts else 0.0, cuts, "hits within 80 ms of cuts"),
            "music_ratio": _global(float(audio.get("music_ratio") or 0.0), 1 if audio else 0, "measured duration share"),
            "lufs_i": _global(float(audio.get("lufs_i") or 0.0), 1 if audio else 0, "integrated loudness"),
        },
        "structure": {
            "hook_window_s": _global(min(2.0, duration), 0, "default suggestion"),
            "sections": [],
        },
        "transfer": {"tempo_factor_min": 0.7, "tempo_factor_max": 1.4, "notes": []},
        "examples": examples,
    }
    found = schema.errors(card, "style-card")
    if found:
        raise ValueError("invalid style card: " + "; ".join(found))
    return card


def _write_json(path: Path, obj: dict) -> None:
    found = schema.errors(obj, "style-card")
    if found:
        raise ValueError("invalid style card: " + "; ".join(found))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def main(args: Namespace) -> int:
    """Implement the ``card`` command."""
    measure_path = Path(args.measure_json)
    if not measure_path.is_file():
        sys.stderr.write(f"editmetry: measure file not found: {measure_path} / ölçüm dosyası bulunamadı\n")
        return 2
    try:
        measure = json.loads(measure_path.read_text(encoding="utf-8"))
        schema.check(measure, "measure")
        _write_json(Path(args.out), build_card(measure, args.name))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        sys.stderr.write(f"editmetry: cannot build card: {exc} / stil kartı oluşturulamadı\n")
        return 2
    return 0

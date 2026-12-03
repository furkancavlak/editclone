"""Positive and negative controls for quality comparisons."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

from editmetry import proc, schema
from editmetry.check.compare import FLOORS, METRIC_IDS, compare, metrics


MeasureFn = Callable[[Path, Path], Path]


def tolerances_from(ref_metrics: dict, reencoded_metrics: dict) -> dict[str, float]:
    """Return three times each absolute control deviation, bounded by floors."""
    tolerances = {}
    for metric_id in METRIC_IDS:
        ref_value = ref_metrics.get(metric_id)
        reencoded_value = reencoded_metrics.get(metric_id)
        deviation = 0.0 if ref_value is None or reencoded_value is None else abs(float(ref_value) - float(reencoded_value))
        tolerances[metric_id] = max(FLOORS[metric_id], 3.0 * deviation)
    return tolerances


def _load_measure(path: Path) -> dict:
    obj = json.loads(path.read_text(encoding="utf-8"))
    found = schema.errors(obj, "measure")
    if found:
        raise ValueError("invalid measure: " + "; ".join(found))
    return obj


def _measure(measure_fn: MeasureFn, video: Path, out_dir: Path) -> dict:
    return _load_measure(Path(measure_fn(video, out_dir)))


def _summary(items: list[dict]) -> tuple[bool, list[str]]:
    dropped = [item["id"] for item in items if not item["in_range"]]
    return not dropped, dropped


def _not_run(detail: str) -> dict:
    return {"ran": False, "passed": False, "detail": detail}


def run_controls(
    ref_video: Path,
    ref_measure: dict,
    work_dir: Path,
    measure_fn: MeasureFn | None = None,
    degraded_video: Path | None = None,
    ablations: dict[str, tuple[Path, list[str]]] | None = None,
) -> dict:
    """Run self, re-encode, and optional negative controls."""
    schema.check(ref_measure, "measure")
    if measure_fn is None:
        from editmetry.measure.bundle import measure as measure_fn

    ref_video = Path(ref_video)
    if not ref_video.is_file():
        raise ValueError(f"reference video not found: {ref_video}")
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    floor_comparison = compare(ref_measure, ref_measure, FLOORS)
    self_passed, _ = _summary(floor_comparison)
    self_control = {"ran": True, "passed": self_passed, "detail": f"{sum(i['in_range'] for i in floor_comparison)} of 8 in range"}

    width = int(ref_measure["source"]["width"])
    height = int(ref_measure["source"]["height"])
    reencoded_video = work_dir / "reencode.mp4"
    proc.ffmpeg(
        [
            "-i", ref_video,
            "-map", "0:v:0", "-map", "0:a?",
            "-vf", f"scale=trunc(iw*0.9/2)*2:trunc(ih*0.9/2)*2,scale={width}:{height}",
            "-c:v", "libx264", "-crf", "28", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k",
            reencoded_video,
        ],
        timeout=600,
    )
    reencoded_measure = _measure(measure_fn, reencoded_video, work_dir / "reencode-measure")
    floor_reencode = compare(ref_measure, reencoded_measure, FLOORS)
    reencode_passed, reencode_dropped = _summary(floor_reencode)
    reencode_control = {
        "ran": True,
        "passed": reencode_passed,
        "detail": "8 of 8 in range" if reencode_passed else "out of range: " + ", ".join(reencode_dropped),
    }
    tolerances = tolerances_from(metrics(ref_measure), metrics(reencoded_measure))

    degraded_control = _not_run("not supplied")
    if degraded_video is not None:
        degraded_measure = _measure(measure_fn, Path(degraded_video), work_dir / "degraded-measure")
        degraded_results = compare(ref_measure, degraded_measure, tolerances)
        _, dropped = _summary(degraded_results)
        degraded_control = {
            "ran": True,
            "passed": bool(dropped),
            "detail": "out of range: " + ", ".join(dropped) if dropped else "no measure dropped",
        }

    ablation_controls = []
    for label, (video, expected_ids) in (ablations or {}).items():
        safe_label = re.sub(r"[^a-z0-9_]+", "_", label.lower()).strip("_") or "ablation"
        ablation_measure = _measure(measure_fn, Path(video), work_dir / f"ablation-{safe_label}-measure")
        results = compare(ref_measure, ablation_measure, tolerances)
        actual = {item["id"] for item in results if not item["in_range"]}
        expected = set(expected_ids)
        missing = sorted(expected - actual)
        unexpected = sorted(actual - expected)
        passed = not missing and not unexpected
        detail_parts = [f"{label}: dropped " + (", ".join(sorted(actual)) or "none")]
        if missing:
            detail_parts.append("missing " + ", ".join(missing))
        if unexpected:
            detail_parts.append("unexpected " + ", ".join(unexpected))
        ablation_controls.append({"ran": True, "passed": passed, "detail": "; ".join(detail_parts)})

    return {
        "controls": {
            "self": self_control,
            "reencode": reencode_control,
            "degraded": degraded_control,
            "ablation": ablation_controls,
        },
        "tolerances": tolerances,
    }

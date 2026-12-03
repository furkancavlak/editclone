"""Build ``quality-report.json`` for a rendered output folder."""
from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path
from typing import Callable

from editmetry import proc, schema
from editmetry.check.compare import FLOORS, compare
from editmetry.check.controls import run_controls


MeasureFn = Callable[[Path, Path], Path]
_MEASURE_FN: MeasureFn | None = None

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


def _load_json(path: Path, schema_name: str) -> dict:
    obj = json.loads(path.read_text(encoding="utf-8"))
    found = schema.errors(obj, schema_name)
    if found:
        raise ValueError(f"invalid {schema_name}: " + "; ".join(found))
    return obj


def _write_json(path: Path, obj: dict, schema_name: str) -> None:
    found = schema.errors(obj, schema_name)
    if found:
        raise ValueError(f"invalid {schema_name}: " + "; ".join(found))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def _resolve_measure_fn(measure_fn: MeasureFn | None) -> MeasureFn:
    if measure_fn is not None:
        return measure_fn
    if _MEASURE_FN is not None:
        return _MEASURE_FN
    from editmetry.measure.bundle import measure

    return measure


def _not_run_controls() -> dict:
    item = {"ran": False, "passed": False, "detail": "reference video unavailable"}
    return {"self": dict(item), "reencode": dict(item), "degraded": dict(item), "ablation": []}


def _tempo_note(ref_measure: dict, out_measure: dict) -> list[dict]:
    ref_speech = ref_measure.get("speech")
    out_speech = out_measure.get("speech")
    if not isinstance(ref_speech, dict) or not isinstance(out_speech, dict):
        return []
    ref_wps = float(ref_speech.get("wps") or 0.0)
    out_wps = float(out_speech.get("wps") or 0.0)
    if ref_wps <= 0:
        return []
    factor = out_wps / ref_wps
    if 0.70 <= factor <= 1.40:
        return []
    return [
        {
            "t_s": 0.0,
            "issue": "tempo_not_transferable",
            "evidence_frame": 0,
            "confidence": 1.0,
            "fix": "Adjust the speaking tempo or choose a closer reference.",
            "suggestion": True,
        }
    ]


def build_report(out_dir: Path, ref_measure_path: Path, measure_fn: MeasureFn | None = None) -> Path:
    """Measure ``final.mp4``, run available controls, and write a quality report."""
    out_dir = Path(out_dir)
    final_video = out_dir / "final.mp4"
    ref_measure_path = Path(ref_measure_path)
    if not final_video.is_file():
        raise ValueError(f"output video not found: {final_video}")
    if not ref_measure_path.is_file():
        raise ValueError(f"reference measure not found: {ref_measure_path}")

    ref_measure = _load_json(ref_measure_path, "measure")
    selected_measure = _resolve_measure_fn(measure_fn)
    out_measure_dir = out_dir / "out-measure"
    measured_path = Path(selected_measure(final_video, out_measure_dir))
    out_measure = _load_json(measured_path, "measure")
    canonical_measure_path = out_measure_dir / "measure.json"
    if measured_path.resolve() != canonical_measure_path.resolve():
        _write_json(canonical_measure_path, out_measure, "measure")

    ref_video = Path(ref_measure["source"]["path"])
    if ref_video.is_file():
        control_result = run_controls(ref_video, ref_measure, out_dir / "controls", selected_measure)
        controls = control_result["controls"]
        tolerances = control_result["tolerances"]
    else:
        controls = _not_run_controls()
        tolerances = dict(FLOORS)

    compared = compare(ref_measure, out_measure, tolerances)
    report = {
        "schema": "editmetry.quality-report/v1",
        "gates": [{"id": gate_id, "status": "skip", "evidence": "not built"} for gate_id in _GATE_IDS],
        "metrics": compared,
        "in_range_count": sum(item["in_range"] for item in compared),
        "metric_count": len(compared),
        "controls": controls,
        "notes": _tempo_note(ref_measure, out_measure),
        "fix_rounds": 0,
    }
    report_path = out_dir / "quality-report.json"
    _write_json(report_path, report, "quality-report")
    return report_path


def main(args: Namespace) -> int:
    """Implement the ``check`` command."""
    try:
        build_report(Path(args.out_dir), Path(args.ref))
    except (OSError, json.JSONDecodeError, ValueError, proc.ProcError, proc.ToolMissing) as exc:
        sys.stderr.write(f"editmetry: cannot check output: {exc} / çıktı denetlenemedi\n")
        return 2
    return 0

"""Build ``quality-report.json`` for a rendered output folder."""
from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path
from typing import Callable

from editclone import proc, schema
from editclone.check.compare import FLOORS, compare, not_measured
from editclone.check.controls import run_controls


MeasureFn = Callable[[Path, Path], Path]
GateFn = Callable[[Path], list[dict]]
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
    from editclone.measure.bundle import measure

    return measure


_NOT_MEASURED = "not measured: no gate checks this yet, so it is not a pass / bu kapı henüz yok, geçti sayılmaz"


def run_gates(final_video: Path) -> list[dict]:
    """The contract's eight gates, filled from the finished-video gates (editclone.gates). Gates nothing measures yet stay
    'skip' with a reason; a skip is never counted as a pass."""
    from editclone.gates import black_frozen, common, loudness, sync

    status = {common.PASSED: "pass", common.FAILED: "fail", common.SKIPPED: "skip"}

    def entry(gate_id: str, r: dict) -> dict:
        evidence = r["summary"] + ("" if not r["reasons"] else ": " + "; ".join(r["reasons"][:6]))
        return {"id": gate_id, "status": status[r["status"]], "evidence": evidence}

    pr = common.probe(final_video)
    problems = []
    if not pr["video"]:
        problems.append("no video stream")
    if not pr["audio"]:
        problems.append("no audio stream")
    if not (pr["duration"] == pr["duration"] and pr["duration"] > 0):
        problems.append("duration unreadable")
    integrity = {"id": "file_integrity", "status": "fail" if problems else "pass",
                 "evidence": "; ".join(problems) if problems else "video %sx%s %.2f fps, audio present, %.3f s" % (
                     pr["video"]["w"], pr["video"]["h"], pr["video"]["fps"], pr["duration"])}
    found = {"file_integrity": integrity}
    for gate_id, module, kwargs in (("black_or_frozen", black_frozen, {}), ("audio_levels", loudness, {"target": -14.0, "tolerance": 1.0}),
                                    ("av_sync", sync, {})):
        try:
            found[gate_id] = entry(gate_id, module.check(str(final_video), **kwargs))
        except (proc.ProcError, proc.ToolMissing, OSError, ValueError) as exc:
            found[gate_id] = {"id": gate_id, "status": "fail", "evidence": f"gate crashed: {exc}"}
    return [found.get(gate_id) or {"id": gate_id, "status": "skip", "evidence": _NOT_MEASURED} for gate_id in _GATE_IDS]


def _not_measured_notes(compared: list[dict]) -> list[dict]:
    return [
        {
            "t_s": 0.0,
            "issue": f"not_measured_{metric_id}",
            "evidence_frame": 0,
            "confidence": 1.0,
            "fix": "This measure was not measured on one or both sides, so it is counted out of range, not as a match.",
            "suggestion": False,
        }
        for metric_id in not_measured(compared)
    ]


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


def build_report(out_dir: Path, ref_measure_path: Path, measure_fn: MeasureFn | None = None, gate_fn: GateFn | None = None) -> Path:
    """Measure ``final.mp4``, run the gates and the available controls, and write a quality report."""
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
        "gates": (gate_fn or run_gates)(final_video),
        "metrics": compared,
        "in_range_count": sum(item["in_range"] for item in compared),
        "metric_count": len(compared),
        "controls": controls,
        "notes": _tempo_note(ref_measure, out_measure) + _not_measured_notes(compared),
        "fix_rounds": 0,
    }
    report_path = out_dir / "quality-report.json"
    _write_json(report_path, report, "quality-report")
    return report_path


def summary_lines(report: dict) -> list[str]:
    """Plain lines for the terminal: how many measures are in range (and how many were not measured), gate by gate."""
    unmeasured = not_measured(report["metrics"])
    lines = [f"measures in range: {report['in_range_count']} of {report['metric_count']}"
             + (f" ({len(unmeasured)} not measured: {', '.join(unmeasured)})" if unmeasured else "")]
    for gate in report["gates"]:
        lines.append(f"gate {gate['id']:<16} {gate['status'].upper():<5} {gate['evidence']}")
    counts = {key: sum(g["status"] == key for g in report["gates"]) for key in ("pass", "fail", "skip")}
    lines.append(f"gates: {counts['pass']} passed, {counts['fail']} failed, {counts['skip']} skipped (not checked)")
    return lines


def main(args: Namespace) -> int:
    """Implement the ``check`` command. Exit 1 when a gate fails (the answer is "no")."""
    try:
        path = build_report(Path(args.out_dir), Path(args.ref))
    except (OSError, json.JSONDecodeError, ValueError, proc.ProcError, proc.ToolMissing) as exc:
        sys.stderr.write(f"editclone: cannot check output: {exc} / çıktı denetlenemedi\n")
        return 2
    report = json.loads(path.read_text(encoding="utf-8"))
    for line in summary_lines(report):
        print(line)
    return 1 if any(gate["status"] == "fail" for gate in report["gates"]) else 0

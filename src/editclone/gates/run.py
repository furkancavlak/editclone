"""`editclone gates <final.mp4>`: the gates that decide "finished". Runs every gate on a rendered file.

  editclone gates <final.mp4> [--lufs -14] [--tolerance 1] [--expected-seconds S] [--ocr-frames 8] [--min-height 48]
                  [--min-text-px 30] [--apply-log FILE] [--lang tr] [--report FILE] [--skip text,...] [--allow-skipped]

Gates (each is editclone/gates/<name>.py, function check(video, **settings) -> {name, status, summary, numbers, reasons, ...}):
  black_frozen  black frames, empty frames, frozen stretches (a held card is allowed)
  loudness      integrated LUFS vs target (+-tolerance), true peak <= -1 dBTP
  sync          audio/video stream lengths and starts, frame count, optional expected length
  text          EasyOCR, at least one frame per second: text below 30 px at a 1080 shorter side (unless its placement is
                decorative in apply-log.json), and text the phone-width pass cannot read
One line per gate; a JSON report (default <video>.gates.json next to the video, or --report); last line RESULT: PASSED |
FAILED | INCOMPLETE. A failing gate exits 1. A gate that could not measure (SKIPPED, e.g. OCR model missing, or --skip) is
listed on its own line and the run is INCOMPLETE (exit 1): a skipped gate never counts as a pass. --allow-skipped turns an
INCOMPLETE run with no failure into exit 0, the skipped gates still printed. A gate that crashes counts as FAILED.
"""
from __future__ import annotations

import importlib
import json
import pathlib
import sys
import time
import traceback
from typing import Callable

from . import common as O

GATES = ["black_frozen", "loudness", "sync", "text"]
VISUAL = ["pop_in", "z_order"]
LABEL = {O.PASSED: "PASSED", O.FAILED: "FAILED", O.SKIPPED: "SKIPPED"}


def run_all(video, *, lufs: float = -14.0, tolerance: float = 1.0, expected_s: float | None = None, ocr_frames: int = 8,
            min_height: float = 48, lang: str | None = None, skip: tuple | list = (), log: Callable[[str], None] = print,
            min_text_px: float = 30, apply_log=None, require_visual_checks: bool = False) -> list[dict]:
    from .visual import read_log

    visual = []
    if require_visual_checks and apply_log is None:
        apply_log = pathlib.Path(video).with_name("apply-log.json")
    if apply_log or require_visual_checks:
        try:
            kinds = {c["kind"] for c in read_log(apply_log).get("visual_checks", [])}
            visual = [name for name in VISUAL if name in kinds]
            if require_visual_checks and not visual:
                visual = VISUAL
        except (OSError, ValueError, KeyError, TypeError):
            visual = VISUAL
    results = []
    for name in GATES + visual:
        if name in skip:
            results.append(O.result(name, O.SKIPPED, "SKIPPED: switched off with --skip"))
            log("GATE %-12s %-8s %s" % (name, "SKIPPED", results[-1]["summary"]))
            continue
        t = time.time()
        try:
            m = importlib.import_module("editclone.gates." + name)
            r = m.check(str(video), target=lufs, tolerance=tolerance, expected_s=expected_s, frames=ocr_frames, min_height=min_height, lang=lang,
                        min_text_px=min_text_px, apply_log=apply_log)
        except Exception as e:  # noqa: BLE001 - a crashing gate is a failed gate, with its trace in the report
            r = O.result(name, O.FAILED, "gate crashed: %s" % e, reasons=["gate crashed: %s" % e, traceback.format_exc()[-400:]])
        r["seconds"] = round(time.time() - t, 1)
        results.append(r)
        log("GATE %-12s %-8s %s" % (name, LABEL[r["status"]], r["summary"]))
        for n in r["reasons"][:12]:
            log("    - " + n)
        if len(r["reasons"]) > 12:
            log("    ... +%d more (JSON report)" % (len(r["reasons"]) - 12))
    return results


def verdict(results: list[dict]) -> str:
    if any(r["status"] == O.FAILED for r in results):
        return "FAILED"
    if any(r["status"] == O.SKIPPED for r in results):
        return "INCOMPLETE"
    return "PASSED"


def main(args) -> int:
    video = pathlib.Path(args.video)
    if not video.is_file():
        print("editclone: video not found: %s / video bulunamadı" % video, file=sys.stderr)
        return 2
    skip = [x for x in (args.skip or "").split(",") if x]
    unknown = [x for x in skip if x not in GATES + VISUAL]
    if unknown:
        print("editclone: unknown gate(s) in --skip: %s (known: %s) / bilinmeyen kapı" % (", ".join(unknown), ", ".join(GATES + VISUAL)), file=sys.stderr)
        return 2
    results = run_all(video, lufs=args.lufs, tolerance=args.tolerance, expected_s=args.expected_seconds, ocr_frames=args.ocr_frames,
                      min_height=args.min_height, lang=args.lang, skip=skip, min_text_px=getattr(args, "min_text_px", 30),
                      apply_log=getattr(args, "apply_log", None), require_visual_checks=getattr(args, "require_visual_checks", False))
    v = verdict(results)
    failed = [r["name"] for r in results if r["status"] == O.FAILED]
    skipped = [r["name"] for r in results if r["status"] == O.SKIPPED]
    report_path = pathlib.Path(args.report) if args.report else video.with_suffix(".gates.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report = dict(schema="editmetry.gates-report/v1", video=str(video), lufs_target=args.lufs, tolerance=args.tolerance,
                  result=v, failed=failed, skipped=skipped, gates=results)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
    print("report: %s" % report_path)
    if skipped:
        print("SKIPPED: %s (not checked: this is not a pass)" % ", ".join(skipped))
    if failed:
        print("FAILED: %s" % ", ".join(failed))
    print("RESULT: %s" % v)
    missing_visual = getattr(args, "require_visual_checks", False) and set(skipped).intersection(VISUAL)
    if v == "PASSED" or (v == "INCOMPLETE" and args.allow_skipped and not missing_visual):
        return 0
    return 1

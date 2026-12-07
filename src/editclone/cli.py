"""Command line entry. The argument surface is fixed here (docs/contracts.md, section "Commands").

Each command is implemented by one function `main(args: argparse.Namespace) -> int` in the module named in COMMANDS.
A command whose module does not exist yet exits with code 2 and says so.
"""
from __future__ import annotations

import argparse
import importlib
import sys

from editclone import __version__

EXIT_OK = 0
EXIT_FAILED = 1          # the command ran and the answer is "no" (doctor found a problem, validate found errors)
EXIT_USAGE = 2           # wrong arguments, missing input file, command not built yet

# command -> (module, function)
COMMANDS: dict[str, tuple[str, str]] = {
    "doctor": ("editclone.doctor", "main"),
    "measure": ("editclone.measure.bundle", "main"),
    "card": ("editclone.card.build", "main"),
    "plan": ("editclone.plan.auto", "main"),
    "validate": ("editclone.plan.validate", "main"),
    "render": ("editclone.render.compose", "main"),
    "check": ("editclone.check.report", "main"),
    "view": ("editclone.view.build", "main"),
    "run": ("editclone.pipeline", "main"),
    # learning side (docs/contracts.md, sections 16 to 22)
    "prepare": ("editclone.learn.prepare", "main"),
    "frames": ("editclone.learn.frames", "main"),
    "collate": ("editclone.learn.collate", "main"),
    "verify": ("editclone.learn.verify", "main"),
    "library": ("editclone.library.store", "main"),
    # apply learned effects (docs/contracts.md, section 23)
    "apply": ("editclone.apply.compose", "main"),
    "sbs": ("editclone.apply.sbs", "main"),
    "brief": ("editclone.library.profile", "main"),
    # the recording's voice chain and the finished-video gates
    "voice": ("editclone.voice.steps", "main"),
    "gates": ("editclone.gates.run", "main"),
    "matte": ("editclone.matte.prepare", "main"),
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="editclone", description="Learn an editor's style or a single effect from finished videos, frame by frame, and apply it to your own recording.")
    p.add_argument("--version", action="version", version=f"editclone {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    s = sub.add_parser("doctor", help="check Python packages, FFmpeg (filters, H.264), Node, HyperFrames, speech and OCR models, fonts, library, free disk")
    s.add_argument("--json", action="store_true", help="print the result as JSON")
    s.add_argument("--library", default=None, metavar="PATH", help="library folder to check (default: EDITCLONE_LIBRARY or ~/editclone-library)")

    s = sub.add_parser("measure", help="measure a video: cuts, zooms, text, words, sound")
    s.add_argument("video")
    s.add_argument("--out", required=True, metavar="DIR", help="folder that receives measure.json and words.json")
    s.add_argument("--lang", default="auto", help="speech language code, e.g. tr, en (default: detect)")
    s.add_argument("--no-speech", action="store_true", help="skip word timing")

    s = sub.add_parser("card", help="write a style card from a reference video's measure.json")
    s.add_argument("measure_json")
    s.add_argument("--out", required=True, metavar="FILE")
    s.add_argument("--name", default=None, help="neutral style name, e.g. fast-challenge-v1")

    s = sub.add_parser("plan", help="write an edit plan for raw footage against a style card")
    s.add_argument("raw_measure_json")
    s.add_argument("style_card_json")
    s.add_argument("--out", required=True, metavar="FILE")
    s.add_argument("--auto", action="store_true", help="rule-based planner (no AI model)")
    s.add_argument("--target-seconds", type=float, default=None, help="wanted length of the output")

    s = sub.add_parser("validate", help="check an edit plan against the schema, the words and the layering rules")
    s.add_argument("plan_json")

    s = sub.add_parser("render", help="render an edit plan to final.mp4")
    s.add_argument("plan_json")
    s.add_argument("--out", required=True, metavar="DIR")
    s.add_argument("--no-overlay", action="store_true", help="base picture and sound only, no graphics layer")
    s.add_argument("--draft", action="store_true", help="faster, lower quality encode")

    s = sub.add_parser("check", help="measure the output and compare it with the reference")
    s.add_argument("out_dir")
    s.add_argument("--ref", required=True, metavar="MEASURE_JSON", help="measure.json of the reference video")

    s = sub.add_parser("view", help="(not built yet) build report.html: reference and output side by side")
    s.add_argument("out_dir")
    s.add_argument("--open", action="store_true", help="open the page in the default browser")

    s = sub.add_parser("run", help="(not built yet) measure, card, plan --auto, render, check, view in one go")
    s.add_argument("reference")
    s.add_argument("raw")
    s.add_argument("--out", required=True, metavar="DIR")
    s.add_argument("--lang", default="auto")
    s.add_argument("--target-seconds", type=float, default=None)

    s = sub.add_parser("prepare", help="turn a reference video or clip into a work folder: every frame as strips, difference strips, overview, chunks")
    s.add_argument("video")
    s.add_argument("--out", required=True, metavar="DIR")
    s.add_argument("--lang", default="auto", help="speech language code, e.g. tr, en (default: detect)")
    s.add_argument("--chunk-seconds", type=float, default=8.0, help="target length of one watcher chunk (default 8)")
    s.add_argument("--frame-width", type=int, default=None, metavar="PX", help="tile width in the strips (default 384 portrait, 768 landscape)")
    s.add_argument("--watch-mode", choices=["standard", "survey"], default="standard")
    s.add_argument("--no-speech", action="store_true", help="skip word timing")

    s = sub.add_parser("frames", help="write a range of frames at full size (or a cropped region) for a closer look")
    s.add_argument("work_dir")
    s.add_argument("--range", required=True, metavar="A-B", help="frame range, end exclusive, e.g. 120-135")
    s.add_argument("--roi", default=None, metavar="x,y,w,h", help="normalized region to crop, e.g. 0.1,0.6,0.8,0.2")
    s.add_argument("--width", type=int, default=None, metavar="PX", help="force the tile width")

    s = sub.add_parser("collate", help="merge the watchers' observation files into one learned timeline and cross-check it against the measurements")
    s.add_argument("--require-coverage", action="store_true", help="finalize after the audited detail pass")
    s.add_argument("work_dir")
    s.add_argument("--out", default=None, metavar="FILE")

    s = sub.add_parser("verify", help="check a learning file (prepare, observations, learned timeline, rules, editor, effect) or a library record folder")
    s.add_argument("path")
    s.add_argument("--prepare", default=None, metavar="DIR", help="work folder the file belongs to")
    s.add_argument("--require-coverage", action="store_true", help="check prepared images against host image responses and detail reviews")

    s = sub.add_parser("library", help="list, check or export what has been learned")
    s.add_argument("action", choices=["list", "check", "export"])
    s.add_argument("record_dir", nargs="?", default=None, help="record folder (check: omit to check the whole library; export: required)")
    s.add_argument("--library", default=None, metavar="PATH", help="library folder (default: EDITCLONE_LIBRARY or ~/editclone-library)")
    s.add_argument("--json", action="store_true", help="print the listing as JSON")
    s.add_argument("--out", default=None, metavar="DIR", help="export: folder that receives the shareable copy of the record")

    s = sub.add_parser("apply", help="render an apply plan: the recording, cut by its time map, with learned effects placed on it")
    s.add_argument("plan_json")
    s.add_argument("--out", required=True, metavar="DIR", help="folder that receives final.mp4 and apply-log.json")
    s.add_argument("--library", default=None, metavar="PATH", help="library folder (default: the plan's library, EDITCLONE_LIBRARY or ~/editclone-library)")
    s.add_argument("--editor", default=None, metavar="ID", help="the editor this edit is in the style of (must match the plan's editor; its overrides.json applies)")
    s.add_argument("--draft", action="store_true", help="faster, lower quality encode")

    s = sub.add_parser("brief", help="collect ONE editor's taste (profile, rules, effects, used objects) for the apply planner")
    s.add_argument("--editor", required=True, metavar="ID", help="editor record name (list them with `editclone library list`)")
    s.add_argument("--library", default=None, metavar="PATH", help="library folder (default: EDITCLONE_LIBRARY or ~/editclone-library)")
    s.add_argument("--out", default=None, metavar="FILE", help="write editmetry.planner-inputs/v1 here (e.g. REC/planner-inputs.json)")
    s.add_argument("--json", action="store_true", help="print the document instead of the summary")
    s.add_argument("--recording", default=None, metavar="FILE", help="raw recording: measure its light and camera motion against the editor's footage_requirements (footage_warnings)")

    s = sub.add_parser("sbs", help="two videos side by side with labels and frame numbers (optional difference panel)")
    s.add_argument("a", help="left video (e.g. the reference)")
    s.add_argument("b", help="right video (e.g. ours); its height, frame rate and sound are used")
    s.add_argument("--out", required=True, metavar="FILE")
    s.add_argument("--labels", default=None, metavar="A,B", help="panel names (default: file names)")
    s.add_argument("--diff", action="store_true", help="add a third panel: absolute difference x4")
    s.add_argument("--range", default=None, metavar="A-B", help="only frames A..B-1")
    s.add_argument("--font", default=None, metavar="FILE", help="label font file (default: a system font)")

    s = sub.add_parser("voice", help="the recording's voice: chunked transcript, retakes found and reviewed, repeat gate, kept ranges")
    vs = s.add_subparsers(dest="step", required=True, metavar="step")
    v = vs.add_parser("prepare", help="denoise, transcribe chunk by chunk, find islands, retakes and hidden restarts; write map.md and manual-draft.json")
    v.add_argument("inputs", nargs="+", metavar="recording", help="recording(s) (video or audio); several are joined with 0.5 s of silence")
    v.add_argument("--out", required=True, metavar="DIR", help="work folder of the voice chain")
    v.add_argument("--lang", default="auto", help="speech language code, e.g. tr, en (default: detect once)")
    v.add_argument("--script", default=None, metavar="FILE", help="the script, if there is one: small confidence bonus, and the repeat gate counts phrases against it")
    v.add_argument("--denoise", choices=["light", "normal", "strong", "off"], default="normal", help="DeepFilterNet limit (skipped with a note when not installed)")
    v.add_argument("--lufs", type=float, default=-23.0, help="flat gain target of the working voice")
    v.add_argument("--model", default=None, help="faster-whisper model name or folder (default large-v3-turbo; never downloaded)")
    v.add_argument("--fast", action="store_true", help="skip the hidden-restart scans A/B/C (reported as SKIPPED)")
    v.add_argument("--fresh", action="store_true", help="ignore cached results and start over")
    v = vs.add_parser("manual", help="render the reviewed retake list, run the repeat gate on the preview, write check.html")
    v.add_argument("dir", metavar="DIR")
    v.add_argument("--list", default=None, metavar="FILE", help="reviewed list (default DIR/manual.json)")
    v.add_argument("--draft", action="store_true", help="use the automatic draft (DIR/manual-draft.json) instead of manual.json")
    v.add_argument("--fast", action="store_true", help="join gate on energy only, no Whisper re-check (reported as SKIPPED)")
    v = vs.add_parser("apply", help="apply the owner's choices: final.wav, final-words.json and keep.json")
    v.add_argument("dir", metavar="DIR")
    v.add_argument("--choices", default=None, metavar="FILE", help="choices.json downloaded from check.html (default DIR/choices.json if present)")
    v.add_argument("--sentence", default=None, help='the sentence check.html writes: "Voice check: 3, 19 wrong; 86 cut too."')
    v.add_argument("--lufs", type=float, default=-23.0)
    v.add_argument("--fast", action="store_true", help="no Whisper re-check, words mapped through the cut map (reported as SKIPPED)")
    v.add_argument("--source-words", action="store_true", help="map the source words through the cuts instead of transcribing the cut voice")

    s = sub.add_parser("gates", help="run the finished-video gates: black/frozen, loudness, sync, text readable on a phone")
    s.add_argument("video")
    s.add_argument("--lufs", type=float, default=-14.0, help="loudness target (default -14)")
    s.add_argument("--tolerance", type=float, default=1.0, help="loudness tolerance in LU (default 1)")
    s.add_argument("--expected-seconds", type=float, default=None, metavar="S", help="the file must be this long (+-0.05 s), e.g. the cut voice")
    s.add_argument("--ocr-frames", type=int, default=8, help="minimum sample frames of the text gate (default 8; at least one per second is always taken)")
    s.add_argument("--min-height", type=float, default=48, help="text gate: a box at least this high (px at a 1080 shorter side) must also be found at phone width")
    s.add_argument("--min-text-px", type=float, default=30, help="text gate: ink height below this (px at a 1080 shorter side, ~10 px on a 360 px phone) fails (default 30)")
    s.add_argument("--apply-log", default=None, metavar="FILE", help="apply-log.json whose decorative placements are exempt from the size rule (default: next to the video)")
    s.add_argument("--lang", default="auto", help="text language for OCR, e.g. tr (default: English model only)")
    s.add_argument("--report", default=None, metavar="FILE", help="JSON report (default <video>.gates.json)")
    s.add_argument("--skip", default="", metavar="A,B", help="gates to skip (they are reported as SKIPPED, never as passed)")
    s.add_argument("--allow-skipped", action="store_true", help="exit 0 when nothing failed even if a gate was skipped")
    s.add_argument("--require-visual-checks", action="store_true", help="require approved visual checks and matching object evidence")

    s = sub.add_parser("matte", help="prepare frame-exact person mattes for an apply plan")
    ms = s.add_subparsers(dest="step", required=True, metavar="step")
    m = ms.add_parser("prepare", help="cache grayscale person masks without changing the recording")
    m.add_argument("plan_json")
    m.add_argument("--out", required=True, metavar="DIR")
    m.add_argument("--backend", choices=["auto", "modnet", "mediapipe"], default=None)
    m.add_argument("--device", choices=["auto", "cpu", "cuda"], default=None)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    module_name, func_name = COMMANDS[args.command]
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as e:
        if e.name is not None and module_name.startswith(e.name):
            print(f"editclone: '{args.command}' is not built yet ({module_name} is missing).", file=sys.stderr)
            return EXIT_USAGE
        raise
    return int(getattr(module, func_name)(args) or 0)


if __name__ == "__main__":
    sys.exit(main())

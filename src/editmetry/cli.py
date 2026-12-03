"""Command line entry. The argument surface is fixed here (docs/contracts.md, section "Commands").

Each command is implemented by one function `main(args: argparse.Namespace) -> int` in the module named in COMMANDS.
A command whose module does not exist yet exits with code 2 and says so.
"""
from __future__ import annotations

import argparse
import importlib
import sys

from editmetry import __version__

EXIT_OK = 0
EXIT_FAILED = 1          # the command ran and the answer is "no" (doctor found a problem, validate found errors)
EXIT_USAGE = 2           # wrong arguments, missing input file, command not built yet

# command -> (module, function)
COMMANDS: dict[str, tuple[str, str]] = {
    "doctor": ("editmetry.doctor", "main"),
    "measure": ("editmetry.measure.bundle", "main"),
    "card": ("editmetry.card.build", "main"),
    "plan": ("editmetry.plan.auto", "main"),
    "validate": ("editmetry.plan.validate", "main"),
    "render": ("editmetry.render.compose", "main"),
    "check": ("editmetry.check.report", "main"),
    "view": ("editmetry.view.build", "main"),
    "run": ("editmetry.pipeline", "main"),
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="editmetry", description="Measure a reference video's editing language and apply it to raw talking footage.")
    p.add_argument("--version", action="version", version=f"editmetry {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    s = sub.add_parser("doctor", help="check ffmpeg, GPU encoder, Node, HyperFrames, speech model, free disk")
    s.add_argument("--json", action="store_true", help="print the result as JSON")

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

    s = sub.add_parser("view", help="build report.html: reference and output side by side")
    s.add_argument("out_dir")
    s.add_argument("--open", action="store_true", help="open the page in the default browser")

    s = sub.add_parser("run", help="measure, card, plan --auto, render, check, view in one go")
    s.add_argument("reference")
    s.add_argument("raw")
    s.add_argument("--out", required=True, metavar="DIR")
    s.add_argument("--lang", default="auto")
    s.add_argument("--target-seconds", type=float, default=None)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    module_name, func_name = COMMANDS[args.command]
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as e:
        if e.name is not None and module_name.startswith(e.name):
            print(f"editmetry: '{args.command}' is not built yet ({module_name} is missing).", file=sys.stderr)
            return EXIT_USAGE
        raise
    return int(getattr(module, func_name)(args) or 0)


if __name__ == "__main__":
    sys.exit(main())

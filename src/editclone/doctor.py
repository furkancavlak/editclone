"""`editclone doctor`: is this computer ready? One line per check: OK, WARN (works, with a limit) or MISSING (something
a command needs is not there), each MISSING/WARN with what to do. Exit 0 when nothing required is missing, else 1.

Nothing is installed or downloaded here; the lines say which command the user runs.
"""
from __future__ import annotations

import importlib
import importlib.metadata as md
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from editclone import paths, proc

OK, WARN, MISSING = "OK", "WARN", "MISSING"
# import name -> (distribution, what needs it)
REQUIRED = {
    "numpy": ("numpy", "everything"), "cv2": ("opencv-python", "measure, prepare, gates"),
    "scenedetect": ("scenedetect", "measure"), "librosa": ("librosa", "measure"), "scipy": ("scipy", "voice"),
    "soundfile": ("soundfile", "voice"), "faster_whisper": ("faster-whisper", "voice, measure, prepare"),
    "jsonschema": ("jsonschema", "verify, library, apply"), "PIL": ("Pillow", "apply (effect recipes), sbs"),
}
# import name -> (distribution, what happens without it, how to add it)
OPTIONAL = {"easyocr": ("easyocr", "the text gate of `editclone gates` reports SKIPPED", "pip install -e .[ocr]"),
            "pyloudnorm": ("pyloudnorm", "the voice chain uses its built-in BS.1770 loudness (same algorithm)", "pip install -e .[loudness]"),
            "onnxruntime": ("onnxruntime", "MODNet person matting is unavailable; matte placements use MediaPipe or the plain card", "pip install -e .[matte]"),
            "mediapipe": ("mediapipe", "matting falls from MODNet directly to a plain card", "pip install -e .[matte]")}
FFMPEG_FILTERS_REQUIRED = ("scale", "pad", "hstack", "blend", "lutrgb", "loudnorm", "ebur128", "trim", "fps")
NODE_MIN = (22, 19)


def _line(name: str, status: str, detail: str, fix: str = "", required: bool = True) -> dict:
    return {"name": name, "status": status, "detail": detail, "fix": fix, "required": required}


def check_python() -> list[dict]:
    v = sys.version_info
    out = [_line("python", OK if v >= (3, 12) else MISSING, "%d.%d.%d (%s)" % (v.major, v.minor, v.micro, sys.executable),
                 "" if v >= (3, 12) else "install Python 3.12 or newer")]
    if v >= (3, 13):
        out.append(_line("python version", WARN, "tested on 3.12; the fast tests also passed on 3.14",
                         "if a package fails to install, use Python 3.12", required=False))
    return out


def check_packages() -> list[dict]:
    out = []
    for module, (dist, need) in REQUIRED.items():
        try:
            importlib.import_module(module)
            out.append(_line(dist, OK, "installed (%s)" % _version(dist)))
        except Exception as exc:  # noqa: BLE001 - any import failure is a missing package for the user
            out.append(_line(dist, MISSING, "needed by %s: %s" % (need, str(exc)[:80]), "pip install -e .[dev] (in the checkout's virtual environment)"))
    for module, (dist, without, fix) in OPTIONAL.items():
        try:
            importlib.import_module(module)
            out.append(_line(dist, OK, "installed (%s)" % _version(dist), required=False))
        except Exception:  # noqa: BLE001
            out.append(_line(dist, WARN, "optional, not installed: %s" % without, fix, required=False))
    names = {d.metadata["Name"].lower() for d in md.distributions() if d.metadata["Name"]}
    if {"opencv-python", "opencv-python-headless"} <= names:
        out.append(_line("opencv", WARN, "both opencv-python and opencv-python-headless are installed (an older version asked for the headless one); they share one cv2 folder",
                         "pip uninstall -y opencv-python-headless opencv-python && pip install -e .", required=False))
    return out


def _version(dist: str) -> str:
    try:
        return md.version(dist)
    except md.PackageNotFoundError:
        return "?"


def check_ffmpeg() -> list[dict]:
    out = []
    try:
        ffmpeg, ffprobe = proc.tool("ffmpeg"), proc.tool("ffprobe")
    except proc.ToolMissing as exc:
        return [_line("ffmpeg", MISSING, str(exc).split(" / ")[0], "install FFmpeg (a 'full' build) and put ffmpeg and ffprobe on PATH, or set EDITCLONE_FFMPEG / EDITCLONE_FFPROBE")]
    first = proc.run([ffmpeg, "-hide_banner", "-version"], timeout=60, check=False).stdout.splitlines()
    out.append(_line("ffmpeg", OK, (first[0] if first else "?")[:90]))
    out.append(_line("ffprobe", OK, ffprobe))
    from editclone.apply.sbs import ffmpeg_filters

    filters = ffmpeg_filters()
    missing = [f for f in FFMPEG_FILTERS_REQUIRED if f not in filters]
    out.append(_line("ffmpeg filters", MISSING if missing else OK, ("missing: " + ", ".join(missing)) if missing else ", ".join(FFMPEG_FILTERS_REQUIRED),
                     "install a 'full' FFmpeg build" if missing else ""))
    if "drawtext" not in filters:
        out.append(_line("ffmpeg drawtext", WARN, "this build has no drawtext (no libfreetype): sbs draws its labels with Pillow instead (slower)", required=False))
    encoders = proc.run([ffmpeg, "-hide_banner", "-encoders"], timeout=60, check=False).stdout
    has_x264 = re.search(r"\slibx264\s", encoders) is not None
    out.append(_line("ffmpeg libx264", OK if has_x264 else MISSING, "H.264 encoder" if has_x264 else "no libx264 encoder", "" if has_x264 else "install a 'full' FFmpeg build"))
    return out


def _node_version(node: str) -> tuple[int, ...] | None:
    text = proc.run([node, "--version"], timeout=30, check=False).stdout.strip().lstrip("v")
    try:
        return tuple(int(x) for x in text.split(".")[:2])
    except ValueError:
        return None


def check_node() -> list[dict]:
    try:
        node = proc.tool("node")
    except proc.ToolMissing:
        return [_line("node", MISSING, "Node.js not found (HyperFrames renders the effects' graphics)", "install Node.js %d.%d or newer" % NODE_MIN)]
    version = _node_version(node)
    out = [_line("node", OK if version and version >= NODE_MIN else WARN, "v%s (%s)" % (".".join(map(str, version or ())), node),
                 "" if version and version >= NODE_MIN else "HyperFrames wants Node.js %d.%d or newer" % NODE_MIN)]
    override = paths.setting("HYPERFRAMES")
    cli = Path(override) if override else paths.repo_root() / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
    out.append(_line("hyperframes", OK if cli.is_file() else MISSING, str(cli) if cli.is_file() else "not found at %s" % cli,
                     "" if cli.is_file() else "run `npm install` in the editclone checkout (or set EDITCLONE_HYPERFRAMES)"))
    return out


def check_models() -> list[dict]:
    from editclone.voice import transcribe

    out = []
    from editclone.matte import backends as matte_backends

    # Optional: without a model every matte placement keeps the whole scene as a plain card (never a failure).
    for name in ("modnet", "mediapipe"):
        ok, why = matte_backends.valid_model(name)
        out.append(_line("matte " + name, OK if ok else WARN, why,
                         "run `editclone setup --matte auto`" if not ok else "", required=False))
    ok, where = transcribe.model_ready()
    name = transcribe.model_name()
    out.append(_line("speech model", OK if ok else MISSING, "faster-whisper %s %s" % (name, "found" if ok else "not found in %s" % where),
                     "" if ok else 'download it once: python -c "from faster_whisper import WhisperModel; WhisperModel(\'%s\')" '
                                   "(editclone itself never downloads)" % name))
    try:
        import ctranslate2
        gpus = ctranslate2.get_cuda_device_count()
    except Exception:  # noqa: BLE001
        gpus = 0
    libs_ok, libs_why = _cuda_libraries() if gpus else (False, "")
    if gpus and libs_ok:
        out.append(_line("speech on GPU", OK, "%d CUDA device(s), cuBLAS/cuDNN load" % gpus, required=False))
    elif gpus:
        out.append(_line("speech on GPU", WARN, "%d CUDA device(s) but %s: speech runs on the CPU (int8), slower but the same words" % (gpus, libs_why),
                         "optional: pip install nvidia-cublas-cu12 nvidia-cudnn-cu12 (in this environment), or set EDITCLONE_CUDA_DLL to a folder with them",
                         required=False))
    else:
        out.append(_line("speech on GPU", WARN, "no CUDA device: speech runs on the CPU (int8), slower but the same words", required=False))
    from editclone.gates import text

    ok, why = text.model_ready()
    out.append(_line("ocr model", OK if ok else WARN, why if ok else "text gate will be SKIPPED: " + why,
                     "" if ok else "pip install -e .[ocr]; put the EasyOCR weights (craft_mlt_25k.pth + the language model) in %s" % text.model_dir(), required=False))
    return out


def _cuda_libraries() -> tuple[bool, str]:
    """Can the CUDA libraries faster-whisper needs be loaded (the same search the voice chain does)? Windows only; elsewhere assumed."""
    if os.name != "nt":
        return True, ""
    import ctypes

    extra = paths.setting("CUDA_DLL")
    if extra and os.path.isdir(extra):
        os.add_dll_directory(extra)
        os.environ["PATH"] = extra + os.pathsep + os.environ.get("PATH", "")
    else:
        from editclone.measure.speech import _add_cuda_dll_directories
        _add_cuda_dll_directories()
    for dll in ("cublas64_12.dll", "cudnn64_9.dll"):
        try:
            ctypes.WinDLL(dll)
        except OSError:
            return False, "%s cannot be loaded" % dll
    return True, ""


def check_tools() -> list[dict]:
    from editclone.apply import sbs

    try:
        font = sbs._font(None)
        return [_line("label font", OK, font, required=False)]
    except ValueError:
        return [_line("label font", WARN, "no system font found: sbs uses Pillow's built-in font", "or pass --font FILE", required=False)]


def check_library(path: str | None = None) -> list[dict]:
    from editclone.library import store

    root = store.root(path)
    if not root.is_dir():
        return [_line("library", WARN, "no library yet at %s (it is created when you learn the first editor)" % root,
                      "set EDITCLONE_LIBRARY to use another folder", required=False)]
    editors, effects = store.editors(root), store.effects(root)
    problems = store.check_library(root)
    out = [_line("library", OK if not problems else WARN, "%s: %d editors, %d effects, %d problems" % (root, len(editors), len(effects), len(problems)),
                 "" if not problems else "editclone library check", required=False)]
    stale = []
    for item in effects:
        recipe = Path(item["dir"]) / "recipe"
        for f in sorted(recipe.glob("*.py")) + sorted(recipe.glob("*.mjs")) if recipe.is_dir() else []:
            try:
                text = f.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if re.search(r"[A-Za-z]:[\\/]Users[\\/]|/(?:Users|home)/[^/\s]+/", text):
                stale.append("%s/%s" % (item["name"], f.name))
    if stale:
        out.append(_line("recipe paths", WARN, "recipes with an absolute local path as a default: %s (the engine sets EDITCLONE_REPO, so apply is not affected)"
                         % ", ".join(stale), "change the default to os.environ['EDITCLONE_REPO'] before sharing", required=False))
    return out


def check_disk() -> list[dict]:
    free = shutil.disk_usage(paths.cache_dir()).free / 1e9
    return [_line("free disk", OK if free >= 10 else WARN, "%.0f GB free at the cache folder %s" % (free, paths.cache_dir()),
                  "" if free >= 10 else "renders and caches need several GB", required=False)]


def run(library: str | None = None) -> list[dict]:
    lines: list[dict] = []
    for name in ("python", "packages", "ffmpeg", "node", "models", "tools", "disk"):
        try:
            lines.extend(globals()["check_" + name]())
        except Exception as exc:  # noqa: BLE001 - a broken check is reported, never a traceback
            lines.append(_line(name, MISSING, "check crashed: %s" % exc))
    try:
        lines.extend(check_library(library))
    except Exception as exc:  # noqa: BLE001
        lines.append(_line("library", WARN, "check crashed: %s" % exc, required=False))
    return lines


def main(args: Any) -> int:
    lines = run(getattr(args, "library", None))
    bad = [line for line in lines if line["status"] == MISSING and line["required"]]
    if getattr(args, "json", False):
        print(json.dumps({"schema": "editmetry.doctor/v1", "ok": not bad, "checks": lines}, ensure_ascii=False, indent=1))
    else:
        for line in lines:
            print("%-8s %-16s %s" % (line["status"], line["name"], line["detail"]))
            if line["fix"] and line["status"] != OK:
                print("%-8s %-16s -> %s" % ("", "", line["fix"]))
        if bad:
            print("Installed as a Claude Code plugin? `editclone setup` installs or repairs all of the above by itself.")
        print("RESULT: %s" % ("READY" if not bad else "NOT READY (%d missing: %s)" % (len(bad), ", ".join(line["name"] for line in bad))))
    return 1 if bad else 0

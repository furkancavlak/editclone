"""Render frame-exact transparent caption ranges with HyperFrames."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from editclone import cache, paths, proc


_TEMPLATE_FILES = ("index.html", "runtime.js", "captions.js", "styles.css")
_PATTERN = "frame_%06d.png"
_FPS = 30


def _check_timeline(timeline: dict) -> None:
    if timeline.get("schema") != "editmetry.timeline/v1":
        raise ValueError("timeline.schema must be 'editmetry.timeline/v1'")
    output = timeline.get("output")
    if not isinstance(output, dict) or output.get("fps") != _FPS:
        raise ValueError("timeline output must use 30 fps")
    if not isinstance(timeline.get("captions", []), list):
        raise ValueError("timeline.captions must be a list")


def _json_for_script(value: object) -> str:
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def build_project(timeline: dict, project_dir: Path) -> Path:
    """Copy the fixed overlay template and embed *timeline* for local rendering."""
    _check_timeline(timeline)
    project_dir = paths.ensure_dir(project_dir)
    source_dir = paths.overlay_dir()
    output = timeline["output"]
    duration_s = output["frames"] / output["fps"]
    replacements = {
        "{{DURATION_S}}": f"{duration_s:.6f}".rstrip("0").rstrip("."),
        "{{WIDTH}}": str(output["width"]),
        "{{HEIGHT}}": str(output["height"]),
    }
    for name in _TEMPLATE_FILES:
        source = source_dir / name
        if not source.is_file():
            raise ValueError(f"overlay template is missing: {source}")
        text = source.read_text(encoding="utf-8")
        if name == "index.html":
            for marker, replacement in replacements.items():
                text = text.replace(marker, replacement)
        (project_dir / name).write_text(text, encoding="utf-8", newline="\n")
    data = "window.EDITCLONE_TIMELINE=" + _json_for_script(timeline) + ";\n"
    (project_dir / "timeline-data.js").write_text(data, encoding="utf-8", newline="\n")
    return project_dir


def _caption_ranges(captions: list[dict]) -> list[dict[str, Any]]:
    ordered = sorted(captions, key=lambda item: (item["out_start_f"], item["out_end_f"]))
    ranges: list[dict[str, Any]] = []
    for group in ordered:
        start_f = int(group["out_start_f"])
        end_f = int(group["out_end_f"])
        if end_f <= start_f:
            raise ValueError("caption end frame must be after its start frame")
        if ranges and start_f - ranges[-1]["end_f"] < 15:
            ranges[-1]["end_f"] = max(ranges[-1]["end_f"], end_f)
            ranges[-1]["captions"].append(group)
        else:
            ranges.append({"start_f": start_f, "end_f": end_f, "captions": [group]})
    return ranges


def _relative_captions(captions: list[dict], start_f: int) -> list[dict]:
    relative = json.loads(json.dumps(captions, ensure_ascii=False))
    for group in relative:
        group["out_start_f"] -= start_f
        group["out_end_f"] -= start_f
        for word in group.get("words", []):
            word["out_start_f"] -= start_f
            word["out_end_f"] -= start_f
    return relative


def _hyperframes_cli() -> Path:
    root = paths.repo_root()
    candidates = [
        root / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs",
        root.parent.parent / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise proc.ToolMissing(
        "HyperFrames CLI was not found in node_modules. / HyperFrames CLI node_modules içinde bulunamadı."
    )


def _hyperframes_version(cli: Path) -> str:
    package_json = cli.parent.parent / "package.json"
    try:
        value = json.loads(package_json.read_text(encoding="utf-8")).get("version")
    except (OSError, json.JSONDecodeError):
        value = None
    return str(value or "unknown")


def _template_hashes() -> dict[str, str]:
    root = paths.overlay_dir()
    return {name: cache.file_sha256(root / name) for name in _TEMPLATE_FILES}


def _frame_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("frame_*.png"))


def _complete_cache(directory: Path, expected: int) -> bool:
    marker = directory / ".complete"
    if not marker.is_file():
        return False
    try:
        frames_text, _version = marker.read_text(encoding="utf-8").strip().split("\t", 1)
    except (OSError, ValueError):
        return False
    return frames_text == str(expected) and len(_frame_files(directory)) == expected


def _tail(result: Any) -> str:
    lines = (str(getattr(result, "stdout", "")) + "\n" + str(getattr(result, "stderr", ""))).splitlines()
    return " | ".join(lines[-8:])


def render_overlay(
    timeline: dict,
    words: list[dict],
    out_dir: Path,
    workers: str | int = "auto",
) -> list[dict]:
    """Render only caption-bearing ranges, returning cached PNG-sequence pieces."""
    del words  # Text and resolved timing are already fixed in timeline.captions.
    _check_timeline(timeline)
    if workers != "auto":
        if isinstance(workers, bool) or int(workers) < 1:
            raise ValueError("workers must be 'auto' or a positive integer")
        workers = int(workers)

    out_dir = paths.ensure_dir(out_dir)
    project = build_project(timeline, out_dir / "overlay-project")
    ranges = _caption_ranges(timeline.get("captions", []))
    if not ranges:
        return []

    cli = _hyperframes_cli()
    version = _hyperframes_version(cli)
    template_hashes = _template_hashes()
    output = timeline["output"]
    cache_root = paths.ensure_dir(paths.cache_dir() / "overlay")
    pieces: list[dict] = []

    for item in ranges:
        start_f = item["start_f"]
        end_f = item["end_f"]
        expected = end_f - start_f
        range_key = cache.key(
            "overlay-range-v1",
            template_hashes,
            _relative_captions(item["captions"], start_f),
            {"width": output["width"], "height": output["height"], "fps": output["fps"]},
            version,
        )
        target = cache_root / range_key
        cached = _complete_cache(target, expected)
        if not cached:
            temp_parent = Path(tempfile.mkdtemp(prefix=f".{range_key}-", dir=cache_root))
            frames_dir = temp_parent / "frames"
            command = [
                proc.tool("node"),
                cli,
                "render",
                project,
                "--format",
                "png-sequence",
                "--output",
                frames_dir,
                "--fps",
                str(_FPS),
                "--quality",
                "looks",
                "--workers",
                str(workers),
                "--start",
                f"{start_f / _FPS:.6f}",
                "--end",
                f"{end_f / _FPS:.6f}",
            ]
            try:
                result = proc.run(command, timeout=1800)
                actual = len(_frame_files(frames_dir))
                if actual != expected:
                    raise proc.ProcError(
                        command,
                        getattr(result, "returncode", 0),
                        f"expected {expected} PNG frames, got {actual}; {_tail(result)}",
                    )
                (frames_dir / ".complete").write_text(
                    f"{expected}\t{version}\n",
                    encoding="utf-8",
                    newline="\n",
                )
                try:
                    os.replace(frames_dir, target)
                except FileExistsError:
                    if not _complete_cache(target, expected):
                        raise ValueError(f"incomplete overlay cache entry: {target}")
            finally:
                shutil.rmtree(temp_parent, ignore_errors=True)
        pieces.append(
            {
                "start_f": start_f,
                "end_f": end_f,
                "dir": str(target),
                "pattern": _PATTERN,
                "cached": cached,
            }
        )
    return pieces

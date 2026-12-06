"""Locate, list and validate learned library records."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from editclone import paths
from editclone.schema import errors as schema_errors


# Folders of a record that hold the reference's pixels (comparison sheets, evidence frames). They stay on the
# owner's disk: every check that reads a record skips them and every export leaves them out.
LOCAL_ONLY = ("evidence", "compare")
_SKIP_ALWAYS = ("__pycache__",)
_MEDIA = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
          ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}
_ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/(?:Users|home|mnt|Volumes|media|private)/)")
WHERE_HEADING = "## Where the editor uses it"
_STYLE_HEADINGS = (
    "## Summary", "## Rhythm", "## Framing and motion", "## Text and captions",
    "## Sound", "## Structure", "## Signature moves", "## Never does", "## Open questions",
)


def root(path: str | None = None) -> Path:
    """Return the explicit, environment, or user-default library path."""
    if path is not None:
        return Path(path).expanduser()
    override = paths.setting("LIBRARY")
    if override:
        return Path(override).expanduser()
    new, legacy = Path.home() / "editclone-library", Path.home() / "editmetry-library"   # legacy: the first name's folder
    return legacy if not new.exists() and legacy.exists() else new


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("JSON root must be an object")
    return value


def _records(base: Path, shelf: str, filename: str) -> list[dict]:
    directory = base / shelf
    if not directory.is_dir():
        return []
    found: list[dict] = []
    for child in sorted((item for item in directory.iterdir() if item.is_dir()), key=lambda item: item.name):
        record_path = child / filename
        if not record_path.is_file():
            continue
        try:
            document = _read_object(record_path)
        except (OSError, json.JSONDecodeError, ValueError):
            document = {}
        found.append({"name": child.name, "dir": str(child), **document})
    return found


def editors(root: Path) -> list[dict]:
    """List editor records in deterministic name order."""
    return _records(Path(root), "editors", "editor.json")


def effects(root: Path) -> list[dict]:
    """List effect records in deterministic name order."""
    return _records(Path(root), "effects", "effect.json")


def _no_path_keys(record_dir: Path) -> list[str]:
    found: list[str] = []

    def walk(value: object, prefix: str) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                current = f"{prefix}.{key}" if prefix else str(key)
                if key == "path" and _looks_like_file(child):
                    found.append(f"{current}: key named path is forbidden in library records")
                walk(child, current)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{prefix}[{index}]")
        elif isinstance(value, str) and _ABSOLUTE.match(value):
            found.append(f"{prefix}: absolute local paths are forbidden in library records")

    for json_path in sorted(record_dir.rglob("*.json")):
        if _local_only(json_path.relative_to(record_dir)):
            continue
        try:
            walk(_read_object(json_path), json_path.relative_to(record_dir).as_posix())
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    return found


def _looks_like_file(value: object) -> bool:
    """A "path" that names a file (separator, drive or file extension), not a drawn path such as "staircase upward"."""
    if not isinstance(value, str):
        return False
    return bool(re.search(r"[\\/]|^[A-Za-z]:|\.[A-Za-z0-9]{2,5}$", value.strip()))


def _local_only(relative: Path) -> bool:
    return bool(relative.parts) and (relative.parts[0] in LOCAL_ONLY or any(part in _SKIP_ALWAYS for part in relative.parts))


def _stray_media(record_dir: Path, allowed: tuple[str, ...] = ()) -> list[str]:
    """Pictures and sound belong in evidence/ or compare/ (local only) or in recipe/ (our own drawing)."""
    found = []
    for item in sorted(record_dir.iterdir()):
        if item.is_file() and item.suffix.lower() in _MEDIA and item.name not in allowed:
            found.append(f"{item.name}: media files belong in evidence/ or compare/ (local only), not in the record")
    return found


def _section_errors(path: Path, heading: str) -> list[str]:
    name = path.name
    if not path.is_file():
        return [f"{name}: file is required"]
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return [f"{name}: cannot read file: {exc}"]
    starts = [index for index, line in enumerate(lines) if line.strip() == heading]
    if not starts:
        return [f"{name}: section {heading!r} is required"]
    body = []
    for line in lines[starts[0] + 1:]:
        if line.startswith("## "):
            break
        body.append(line)
    if not any(line.strip() for line in body):
        return [f"{name}: section {heading!r} must say where and on which words the editor uses the effect"]
    return []


def _shelf(record_dir: Path, shelf: str) -> Path | None:
    base = record_dir.parent.parent / shelf
    return base if base.is_dir() else None


def _style_errors(path: Path) -> list[str]:
    if not path.is_file():
        return ["style.md: file is required"]
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return [f"style.md: cannot read file: {exc}"]
    headings = [(index, line.strip()) for index, line in enumerate(lines) if line.startswith("## ")]
    if [heading for _index, heading in headings] != list(_STYLE_HEADINGS):
        return ["style.md: nine required headings must appear in contract order"]
    found: list[str] = []
    for heading_index, (line_index, heading) in enumerate(headings):
        end = headings[heading_index + 1][0] if heading_index + 1 < len(headings) else len(lines)
        if not any(line.strip() for line in lines[line_index + 1 : end]):
            found.append(f"style.md: {heading} must be followed by text")
    return found


def _editor_record_errors(record_dir: Path) -> list[str]:
    found: list[str] = []
    editor_path = record_dir / "editor.json"
    rules_path = record_dir / "rules.json"
    for path in (editor_path, rules_path):
        if not path.is_file():
            found.append(f"{path.name}: file is required")
    found.extend(_style_errors(record_dir / "style.md"))
    if found and (not editor_path.is_file() or not rules_path.is_file()):
        return found
    try:
        editor = _read_object(editor_path)
        rules = _read_object(rules_path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return found + [f"$: cannot read record JSON: {exc}"]
    found.extend(f"editor.json.{problem}" for problem in schema_errors(editor, "editor"))
    found.extend(f"rules.json.{problem}" for problem in schema_errors(rules, "rules"))
    if editor.get("name") != record_dir.name:
        found.append("editor.json.name: must equal the record folder name")
    if rules.get("editor") != editor.get("name"):
        found.append("rules.json.editor: must equal editor.json name")
    rule_items = rules.get("rules")
    if isinstance(rule_items, list):
        counts = Counter(item.get("status") for item in rule_items if isinstance(item, dict))
        expected = {name: counts[name] for name in ("observation", "candidate", "rule")}
        if editor.get("counts") != expected:
            found.append("editor.json.counts: must equal statuses in rules.json")
    sources = editor.get("sources")
    source_frames: dict[str, int] = {}
    if isinstance(sources, list):
        for index, source in enumerate(sources):
            if not isinstance(source, dict) or not isinstance(source.get("sha256"), str):
                continue
            sha = source["sha256"]
            source_frames[sha] = source.get("frames", 0)
            timeline_path = record_dir / "timeline" / f"{sha[:12]}.json"
            if not timeline_path.is_file():
                found.append(f"editor.json.sources[{index}]: timeline/{sha[:12]}.json is required")
                continue
            try:
                timeline = _read_object(timeline_path)
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                found.append(f"timeline/{sha[:12]}.json: cannot read: {exc}")
                continue
            found.extend(f"timeline/{sha[:12]}.json.{problem}" for problem in schema_errors(timeline, "learned-timeline"))
            timeline_source = timeline.get("source")
            if not isinstance(timeline_source, dict) or timeline_source.get("sha256") != sha:
                found.append(f"timeline/{sha[:12]}.json.source.sha256: must match editor source")
    effects_shelf = _shelf(record_dir, "effects")
    if isinstance(rule_items, list) and effects_shelf is not None:
        for rule_index, rule in enumerate(rule_items):
            element = rule.get("does", {}).get("element") if isinstance(rule, dict) and isinstance(rule.get("does"), dict) else None
            if isinstance(element, str) and element.startswith("effect:") and not (effects_shelf / element[7:] / "effect.json").is_file():
                found.append(f"rules.json.rules[{rule_index}].does.element: effect {element[7:]!r} is not in the library")
    found.extend(_optional_editor_files(record_dir, editor, source_frames, effects_shelf))
    found.extend(_stray_media(record_dir))
    if isinstance(rule_items, list):
        for rule_index, rule in enumerate(rule_items):
            if not isinstance(rule, dict) or not isinstance(rule.get("evidence"), list):
                continue
            for evidence_index, evidence in enumerate(rule["evidence"]):
                if not isinstance(evidence, dict):
                    continue
                sha = evidence.get("source")
                end = evidence.get("end_f")
                if sha not in source_frames:
                    found.append(f"rules.json.rules[{rule_index}].evidence[{evidence_index}].source: unknown editor source")
                elif isinstance(end, int) and end > source_frames[sha]:
                    found.append(f"rules.json.rules[{rule_index}].evidence[{evidence_index}].end_f: exceeds source frames")
    return found


def _optional_editor_files(record_dir: Path, editor: dict, source_frames: dict[str, int], effects_shelf: Path | None) -> list[str]:
    found: list[str] = []
    effects_path = record_dir / "effects.json"
    if effects_path.is_file():
        try:
            seen_doc = _read_object(effects_path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return [f"effects.json: cannot read: {exc}"]
        found.extend(f"effects.json.{problem}" for problem in schema_errors(seen_doc, "editor-effects"))
        for index, item in enumerate(seen_doc.get("seen", []) if isinstance(seen_doc.get("seen"), list) else []):
            if not isinstance(item, dict):
                continue
            sha, end, effect = item.get("source"), item.get("end_f"), item.get("effect")
            if sha not in source_frames:
                found.append(f"effects.json.seen[{index}].source: unknown editor source")
            elif isinstance(end, int) and end > source_frames[sha]:
                found.append(f"effects.json.seen[{index}].end_f: exceeds source frames")
            if isinstance(effect, str) and effects_shelf is not None and not (effects_shelf / effect / "effect.json").is_file():
                found.append(f"effects.json.seen[{index}].effect: effect {effect!r} is not in the library")
    overrides_path = record_dir / "overrides.json"
    if overrides_path.is_file():
        try:
            overrides = _read_object(overrides_path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return found + [f"overrides.json: cannot read: {exc}"]
        found.extend(f"overrides.json.{problem}" for problem in schema_errors(overrides, "overrides"))
        if overrides.get("editor") != editor.get("name"):
            found.append("overrides.json.editor: must equal editor.json name")
        for index, item in enumerate(overrides.get("overrides", []) if isinstance(overrides.get("overrides"), list) else []):
            effect = item.get("effect") if isinstance(item, dict) else None
            if isinstance(effect, str) and effects_shelf is not None and not (effects_shelf / effect / "effect.json").is_file():
                found.append(f"overrides.json.overrides[{index}].effect: effect {effect!r} is not in the library")
    for filename, schema_name in (("design.json", "design"), ("used-objects.json", "used-objects"), ("kullanilan-nesneler.json", "used-objects")):
        path = record_dir / filename
        if not path.is_file():
            continue
        try:
            doc = _read_object(path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            found.append(f"{filename}: cannot read: {exc}")
            continue
        found.extend(f"{filename}.{problem}" for problem in schema_errors(doc, schema_name))
        if doc.get("editor") != editor.get("name"):
            found.append(f"{filename}.editor: must equal editor.json name")
    return found


def _entry_point_errors(record_dir: Path) -> list[str]:
    """The same decision the composer makes (editclone.apply.recipe.entry_point): no entry -> one problem."""
    from editclone.apply.recipe import entry_point

    _entry, problem = entry_point(record_dir, record_dir.name)
    return [problem] if problem else []


def _effect_record_errors(record_dir: Path) -> list[str]:
    effect_path = record_dir / "effect.json"
    if not effect_path.is_file():
        return ["effect.json: file is required"]
    try:
        effect = _read_object(effect_path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return [f"effect.json: cannot read: {exc}"]
    found = [f"effect.json.{problem}" for problem in schema_errors(effect, "effect")]
    if effect.get("name") != record_dir.name:
        found.append("effect.json.name: must equal the record folder name")
    status, kind = effect.get("status"), effect.get("class")
    if status == "accepted":
        if kind == "not_reproducible":
            found.append("effect.json.class: accepted effects cannot be not_reproducible")
        if not (record_dir / "recipe").is_dir():
            found.append("recipe: accepted effects require a recipe directory")
        else:
            found.extend(_entry_point_errors(record_dir))
        preview = record_dir / "preview.mp4"
        if not preview.is_file() or preview.stat().st_size == 0:
            found.append("preview.mp4: accepted effects require a preview rendered from the recipe")
        match_path = record_dir / "match.json"
        if not match_path.is_file():
            found.append("match.json: accepted effects require the comparison rounds")
        else:
            try:
                _read_object(match_path)
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                found.append(f"match.json: cannot read: {exc}")
    if status == "described" and kind != "not_reproducible":
        found.append("effect.json.status: described is only for not_reproducible effects (others are draft or accepted)")
    if kind == "not_reproducible" and (record_dir / "recipe").exists():
        found.append("recipe: not_reproducible effects must not have a recipe")
    found.extend(_section_errors(record_dir / "notes.md", WHERE_HEADING))
    found.extend(_stray_media(record_dir, allowed=("preview.mp4",)))
    return found


def check_record(record_dir: Path) -> list[str]:
    """Return all stable validation problems for one editor or effect record."""
    record = Path(record_dir)
    if (record / "editor.json").exists() or record.parent.name == "editors":
        found = _editor_record_errors(record)
    elif (record / "effect.json").exists() or record.parent.name == "effects":
        found = _effect_record_errors(record)
    else:
        found = ["$: folder is not an editor or effect record"]
    found.extend(_no_path_keys(record))
    return sorted(set(found))


def check_library(library_root: Path) -> list[str]:
    """Check every editor and effect record of a library; each problem is prefixed with its record."""
    found: list[str] = []
    for shelf in ("editors", "effects"):
        base = Path(library_root) / shelf
        if not base.is_dir():
            continue
        for child in sorted((item for item in base.iterdir() if item.is_dir()), key=lambda item: item.name):
            found.extend(f"{shelf}/{child.name}: {problem}" for problem in check_record(child))
    return found


def _is_library(path: Path) -> bool:
    return (path / "editors").is_dir() or (path / "effects").is_dir()


def export_record(record_dir: Path, out_dir: Path) -> tuple[Path, list[str]]:
    """Copy a record for sharing, without evidence/ and compare/ (the reference's pixels) and caches.

    Returns (copy, warnings): a warning names each copied text file that still mentions an absolute local path."""
    record = Path(record_dir)
    problems = check_record(record)
    if problems:
        raise ValueError(f"record is not valid: {problems[0]}")
    target = Path(out_dir) / record.name
    if target.exists():
        raise ValueError(f"export target already exists: {target}")
    warnings: list[str] = []
    for item in sorted(record.rglob("*")):
        relative = item.relative_to(record)
        if _local_only(relative) or item.suffix == ".pyc" or not item.is_file():
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)
        if item.suffix.lower() in {".json", ".md", ".py", ".js", ".mjs", ".html", ".css", ".txt"}:
            try:
                text = item.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if re.search(r"[A-Za-z]:[\\/]Users[\\/]|/(?:Users|home)/[^/\s]+/", text):
                warnings.append(f"{relative.as_posix()}: mentions an absolute local path; review before sharing")
    return target, warnings


def main(args: Any) -> int:
    """CLI entry point for ``editclone library``."""
    library_root = root(getattr(args, "library", None))
    if args.action == "list":
        listing = {"editors": editors(library_root), "effects": effects(library_root)}
        if getattr(args, "json", False):
            print(json.dumps(listing, ensure_ascii=False, sort_keys=True))
        else:
            for item in listing["editors"]:
                counts = item.get("counts") if isinstance(item.get("counts"), dict) else {}
                sources = item.get("sources") if isinstance(item.get("sources"), list) else []
                print(f"editor {item['name']}  {item.get('title', '')}  ({len(sources)} videos; "
                      f"{counts.get('rule', 0)} rules, {counts.get('candidate', 0)} candidates, {counts.get('observation', 0)} observations)")
            for item in listing["effects"]:
                print(f"effect {item['name']}")
        return 0
    record_arg = getattr(args, "record_dir", None)
    if args.action == "export":
        out_arg = getattr(args, "out", None)
        if not record_arg or not out_arg:
            print("editclone: library export needs a record folder and --out / library export kayıt klasörü ve --out ister", file=sys.stderr)
            return 2
        if not Path(record_arg).is_dir():
            print(f"editclone: record folder does not exist: {record_arg} / kayıt klasörü yok: {record_arg}", file=sys.stderr)
            return 2
        try:
            target, warnings = export_record(Path(record_arg), Path(out_arg))
        except (OSError, ValueError) as exc:
            print(f"editclone: export failed: {exc} / dışa aktarma başarısız: {exc}", file=sys.stderr)
            return 1
        for warning in warnings:
            print(f"warning: {warning}", file=sys.stderr)
        print(target)
        return 0
    record = Path(record_arg) if record_arg else library_root
    if not record.is_dir():
        print(f"editclone: record or library folder does not exist: {record} / kayıt ya da kütüphane klasörü yok: {record}", file=sys.stderr)
        return 2
    if _is_library(record) and not (record / "editor.json").exists() and not (record / "effect.json").exists():
        problems = check_library(record)
        for problem in problems:
            print(problem)
        if not problems:
            print(f"library OK: {len(editors(record))} editors, {len(effects(record))} effects, no problems ({record})")
        return 1 if problems else 0
    problems = check_record(record)
    for problem in problems:
        print(problem)
    if not problems:
        print(f"record OK: {record.name}")
    return 1 if problems else 0

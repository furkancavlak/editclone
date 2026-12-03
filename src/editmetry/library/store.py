"""Locate, list and validate learned library records."""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from editmetry.schema import errors as schema_errors


_STYLE_HEADINGS = (
    "## Summary", "## Rhythm", "## Framing and motion", "## Text and captions",
    "## Sound", "## Structure", "## Signature moves", "## Never does", "## Open questions",
)


def root(path: str | None = None) -> Path:
    """Return the explicit, environment, or user-default library path."""
    if path is not None:
        return Path(path).expanduser()
    override = os.environ.get("EDITMETRY_LIBRARY")
    return Path(override).expanduser() if override else Path.home() / "editmetry-library"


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
                if key == "path":
                    found.append(f"{current}: key named path is forbidden in library records")
                walk(child, current)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{prefix}[{index}]")

    for json_path in sorted(record_dir.rglob("*.json")):
        if "evidence" in json_path.parts:
            continue
        try:
            walk(_read_object(json_path), json_path.relative_to(record_dir).as_posix())
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    return found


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
    if effect.get("status") == "accepted":
        if effect.get("class") == "not_reproducible":
            found.append("effect.json.class: accepted effects cannot be not_reproducible")
        if not (record_dir / "recipe").is_dir():
            found.append("recipe: accepted effects require a recipe directory")
    if effect.get("class") == "not_reproducible" and (record_dir / "recipe").exists():
        found.append("recipe: not_reproducible effects must not have a recipe")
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


def main(args: Any) -> int:
    """CLI entry point for ``editmetry library``."""
    library_root = root(getattr(args, "library", None))
    if args.action == "list":
        listing = {"editors": editors(library_root), "effects": effects(library_root)}
        if getattr(args, "json", False):
            print(json.dumps(listing, ensure_ascii=False, sort_keys=True))
        else:
            for item in listing["editors"]:
                print(f"editor {item['name']}")
            for item in listing["effects"]:
                print(f"effect {item['name']}")
        return 0
    record_arg = getattr(args, "record_dir", None)
    if not record_arg:
        print("editmetry: library check needs a record folder / library check kayıt klasörü ister", file=sys.stderr)
        return 2
    record = Path(record_arg)
    if not record.is_dir():
        print(f"editmetry: record folder does not exist: {record} / kayıt klasörü yok: {record}", file=sys.stderr)
        return 2
    problems = check_record(record)
    for problem in problems:
        print(problem)
    return 1 if problems else 0

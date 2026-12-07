"""Validation for files written by watcher and interpreter agents."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from editclone.schema import NAMES, errors as schema_errors


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("JSON root must be an object")
    return value


def _observations_context(obj: dict[str, Any], path: Path, prepare_dir: Path | None) -> list[str]:
    found: list[str] = []
    work_dir = prepare_dir
    if work_dir is None:
        candidate = path.parent.parent / "prepare.json"
        if candidate.is_file():
            work_dir = candidate.parent
    if work_dir is None:
        found.append("$: prepare.json is required to verify observations")
        return found
    prepare_path = work_dir if work_dir.name == "prepare.json" else work_dir / "prepare.json"
    try:
        prepare = _read_json(prepare_path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return [f"$: cannot read prepare.json: {exc}"]
    chunks = prepare.get("chunks")
    matching = [item for item in chunks if isinstance(item, dict) and item.get("id") == obj.get("chunk")] if isinstance(chunks, list) else []
    if not matching:
        found.append(f"chunk: {obj.get('chunk')!r} does not exist in prepare.json")
    else:
        chunk = matching[0]
        if obj.get("start_f") != chunk.get("start_f"):
            found.append("start_f: must equal the chunk start_f in prepare.json")
        if obj.get("end_f") != chunk.get("end_f"):
            found.append("end_f: must equal the chunk end_f in prepare.json")
    source = prepare.get("source")
    if isinstance(source, dict) and obj.get("source_sha256") != source.get("sha256"):
        found.append("source_sha256: must equal prepare.json source.sha256")

    word_indices: set[int] = set()
    words_path = prepare_path.parent / "measure" / "words.json"
    if words_path.is_file():
        try:
            words_doc = _read_json(words_path)
            problems = schema_errors(words_doc, "words")
            if problems:
                found.append(f"$: invalid words.json: {problems[0]}")
            words = words_doc.get("words")
            if isinstance(words, list):
                word_indices = {word.get("i") for word in words if isinstance(word, dict) and isinstance(word.get("i"), int)}
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            found.append(f"$: cannot read words.json: {exc}")
    for index, event in enumerate(obj.get("events", [])):
        if not isinstance(event, dict):
            continue
        tied = event.get("tied_to")
        if isinstance(tied, dict) and tied.get("type") == "word":
            word_index = tied.get("w")
            if not words_path.is_file():
                found.append(f"events[{index}].tied_to.w: words.json is missing")
            elif word_index not in word_indices:
                found.append(f"events[{index}].tied_to.w: word index {word_index} does not exist")
    return found


def verify(path: str | Path, prepare_dir: str | Path | None = None, *, require_coverage: bool = False) -> list[str]:
    """Return stable problems for a learning JSON file or library record folder."""
    target = Path(path)
    if target.is_dir():
        if require_coverage:
            return verify(target / "prepare.json", target, require_coverage=True)
        from editclone.library.store import check_record

        return check_record(target)
    obj = _read_json(target)
    marker = obj.get("schema")
    if not isinstance(marker, str) or not marker.startswith("editmetry.") or not marker.endswith("/v1"):
        return ["schema: missing or unrecognised schema key"]
    name = marker[len("editmetry.") : -len("/v1")]
    if name not in NAMES:
        return [f"schema: unsupported learning schema {marker!r}"]
    found = list(schema_errors(obj, name))
    if name == "observations":
        found.extend(
            _observations_context(
                obj,
                target,
                Path(prepare_dir) if prepare_dir is not None else None,
            )
        )
    if require_coverage and not found:
        from .collate import survey_timeline

        if name not in ("observations", "prepare", "learned-timeline"):
            return ["coverage requires a prepare, observations or learned-timeline file"]
        work = Path(prepare_dir) if prepare_dir else (target.parent.parent if name == "observations" else target.parent)
        if work.name == "prepare.json":
            work = work.parent
        try:
            final, _ = survey_timeline(work, final=True, only_chunk=obj.get("chunk"))
            if name == "learned-timeline" and obj != final:
                found.append("timeline differs from the audited result")
            if name == "observations" and obj != _read_json(work / "observations" / f"{obj['chunk']}.json"):
                found.append("observations differ from audited chunk")
            if name == "prepare" and obj != _read_json(work / "prepare.json"):
                found.append("prepare differs from audited work folder")
        except (OSError, ValueError, KeyError, StopIteration) as error:
            found.append(f"coverage: {error}")
    return sorted(set(found))


def main(args: Any) -> int:
    """CLI entry point for ``editclone verify``."""
    target = Path(args.path)
    if not target.exists():
        print(f"editclone: input does not exist: {target} / girdi yok: {target}", file=sys.stderr)
        return 2
    try:
        problems = verify(target, getattr(args, "prepare", None), require_coverage=getattr(args, "require_coverage", False))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"editclone: cannot verify input: {exc} / girdi doğrulanamadı: {exc}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem)
    return 1 if problems else 0

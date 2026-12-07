"""Editor profiles: everything the apply planner reads about ONE chosen editor (docs/contracts.md section 24).

The planner brief (skill/references/apply-planner.md) holds only questions and the order of work. Every taste choice
(which surfaces a sentence can land on, what the first seconds look like, the budget per block, which effects are the
editor's alphabet, how assets should look, what the editor never does) lives in the editor record, mostly in the
optional ``design.json`` block ``planner``. ``planner_inputs`` collects it for one editor into one document
(``editmetry.planner-inputs/v1``) so a planner agent is handed that editor's taste and nothing else.

Records written before the ``planner`` block existed are read through documented fallbacks (``LEGACY``); every field
that came from a fallback or is missing is listed, so the owner knows what to add.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from editclone.library import store

PROFILE_FIELDS = (
    "read_first", "thinking_order", "sentence_jobs", "surfaces", "structure", "budget",
    "alphabet", "reference_content", "assets", "checks", "never",
)
# field -> key of a design.json written before the planner block (design-language/v2 of the first library)
LEGACY = {
    "thinking_order": "recipe_new_scene",
    "structure": "rhythm.rules",
    "budget": "simplicity",
    "alphabet": "use_now_package",
    "never": "never",
}
OPTIONAL_FIELDS = ("sound", "look", "footage_requirements")   # passed through when the editor has them; never "missing"
USED_OBJECTS = ("used-objects.json", "kullanilan-nesneler.json")   # canonical name first; the second is accepted as legacy
_LIST_FIELDS = {"read_first", "thinking_order", "sentence_jobs", "surfaces", "alphabet", "reference_content", "checks", "never"}


class ProfileError(ValueError):
    """The chosen editor does not exist or its record cannot be read."""


def _read(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProfileError(f"cannot read {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise ProfileError(f"{path.name}: JSON root must be an object")
    return value


def _dig(doc: dict, dotted: str) -> Any:
    value: Any = doc
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def editor_names(library: Path) -> list[str]:
    return [item["name"] for item in store.editors(Path(library))]


def _fold(text: str) -> str:
    """Case- and accent-insensitive key, Turkish-safe ("Kıvılcım" == "kivilcim" == "KIVILCIM")."""
    import unicodedata

    text = text.replace("I", "ı").replace("İ", "i").lower().replace("ı", "i")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return "".join(ch for ch in text if ch.isalnum())


def resolve_editor(library: Path, editor: str) -> str:
    """Record id for *editor*, given as the id, the display ``title`` or one of ``aliases`` in editor.json.

    This is what lets the owner say "edit this raw with <name>": the name is matched
    without case or accents. Unknown names come back unchanged (editor_dir reports them).
    """
    root = Path(library) / "editors"
    # exact folder name first (compared as text: Windows paths ignore case)
    if root.is_dir() and any(f.name == editor and (f / "editor.json").is_file() for f in root.iterdir()):
        return editor
    wanted = _fold(editor)
    if not wanted or not root.is_dir():
        return editor
    for folder in sorted(root.iterdir()):
        record = folder / "editor.json"
        if not record.is_file():
            continue
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        names = [folder.name, data.get("name", ""), data.get("title", ""), *(data.get("aliases") or [])]
        if any(isinstance(n, str) and _fold(n) == wanted for n in names):
            return folder.name
    return editor


def editor_dir(library: Path, editor: str) -> Path:
    """The record folder of *editor* (id, title or alias); ProfileError naming the editors that exist when it is not there."""
    folder = Path(library) / "editors" / resolve_editor(library, editor)
    if not (folder / "editor.json").is_file():
        names = editor_names(library)
        listing = ", ".join(names) if names else "none"
        raise ProfileError(f"editor {editor!r} is not in the library {library} (editors: {listing}; see `editclone library list`)")
    return folder


def used_objects_file(folder: Path) -> Path | None:
    for name in USED_OBJECTS:
        if (folder / name).is_file():
            return folder / name
    return None


def _belongs_to(doc: dict, editor: str, shas: set[str]) -> bool:
    """True when the effect was learned from, designed for, or checked against THIS editor's own videos."""
    learned = doc.get("learned_from") if isinstance(doc.get("learned_from"), dict) else {}
    if learned.get("sha256") in shas:
        return True
    designed = doc.get("designed_from") if isinstance(doc.get("designed_from"), dict) else {}
    if designed.get("editor") == editor:
        return True
    for item in doc.get("checked_against") or []:
        if isinstance(item, dict) and item.get("editor") == editor and item.get("sha256") in shas:
            return True
    return False


def _effect_entry(library: Path, name: str, editor: str | None = None, shas: set[str] | None = None) -> dict:
    record = Path(library) / "effects" / name / "effect.json"
    if not record.is_file():
        return {"name": name, "in_library": False, "usable": False, "why_not": "not on the Effects shelf"}
    doc = _read(record)
    verdict = (doc.get("generalization") or {}).get("verdict")
    status = doc.get("status")
    why = None
    if status in ("described",) or doc.get("class") == "not_reproducible":
        why = "not reproducible: described only"
    elif status == "draft":
        why = "draft: only with allow.draft"
    elif verdict == "this_clip_only":
        why = "this_clip_only: only with allow.this_clip_only"
    if editor is not None and not _belongs_to(doc, editor, shas or set()):
        why = ("not this editor's move: learned from another editor or a neutral demo; build it from this editor's "
               "videos (effect builder) or compare it with them and add checked_against")
    return {"name": name, "in_library": True, "title": doc.get("title"), "kind": doc.get("kind"), "class": doc.get("class"),
            "status": status, "verdict": verdict, "usable": why is None, "why_not": why}


def planner_inputs(library: str | Path | None, editor: str, recording: str | Path | None = None) -> dict:
    """Collect the taste of ONE editor for the apply planner (editmetry.planner-inputs/v1). Deterministic.
    With *recording*, the raw recording is measured against the editor's footage_requirements (footage_warnings)."""
    lib = store.root(str(library) if library is not None else None)
    folder = editor_dir(lib, editor)
    record = _read(folder / "editor.json")
    rules_doc = _read(folder / "rules.json") if (folder / "rules.json").is_file() else {"rules": []}
    design = _read(folder / "design.json") if (folder / "design.json").is_file() else {}
    block = design.get("planner") if isinstance(design.get("planner"), dict) else {}

    profile: dict[str, Any] = {}
    origin: dict[str, str] = {}
    for name in PROFILE_FIELDS:
        if name in block:
            profile[name], origin[name] = block[name], "design.json planner." + name
            continue
        legacy = LEGACY.get(name)
        value = _dig(design, legacy) if legacy else None
        if value is not None:
            profile[name], origin[name] = value, "design.json " + legacy + " (legacy)"
            continue
        if name == "sentence_jobs" and isinstance(design.get("word_to_move"), list):
            jobs = [item.get("word_type") for item in design["word_to_move"] if isinstance(item, dict) and item.get("word_type")]
            if jobs:
                profile[name], origin[name] = jobs, "design.json word_to_move[].word_type (legacy)"
                continue
        if name == "read_first":
            prose = sorted(p.name for p in folder.glob("*.md") if p.name != "style.md")
            profile[name], origin[name] = ["style.md", *prose], "every .md file of the record (legacy)"
            continue
        profile[name], origin[name] = ([] if name in _LIST_FIELDS else {}), "missing"

    for name in OPTIONAL_FIELDS:
        if isinstance(block.get(name), dict):
            profile[name] = block[name]
            origin[name] = "design.json planner." + name
    warnings: list[str] = []
    measured = None
    if recording is not None:
        from editclone.library import footage

        measured = footage.measure(Path(recording))
        warnings = footage.warnings(measured, profile.get("footage_requirements") or {}, profile.get("look") or {})

    rules = []
    effect_names: list[str] = []
    for rule in rules_doc.get("rules", []) if isinstance(rules_doc.get("rules"), list) else []:
        if not isinstance(rule, dict):
            continue
        support = rule.get("support") if isinstance(rule.get("support"), dict) else {}
        rules.append({key: rule.get(key) for key in ("id", "status", "title", "does", "when", "not_when", "limits", "note")}
                     | {"support": {key: support.get(key) for key in ("videos", "times", "opportunities")}})
        element = (rule.get("does") or {}).get("element") if isinstance(rule.get("does"), dict) else None
        if isinstance(element, str) and element.startswith("effect:"):
            effect_names.append(element[7:])
    for letter in profile.get("alphabet") or []:
        if isinstance(letter, str) and (lib / "effects" / letter / "effect.json").is_file():
            effect_names.append(letter)
    shas = {src.get("sha256") for src in record.get("sources", []) if isinstance(src, dict) and src.get("sha256")}
    own_name = record.get("name", editor)
    effects = [_effect_entry(lib, name, own_name, shas) for name in sorted(set(effect_names))]

    used_path = used_objects_file(folder)
    used = _read(used_path) if used_path else {}
    used_objects = {
        "file": used_path.name if used_path else None,
        "objects": [item.get("object") for item in used.get("edits", []) if isinstance(item, dict)],
        "rejected": [item.get("object") for item in used.get("rejected", []) if isinstance(item, dict)],
    }
    return {
        "schema": "editmetry.planner-inputs/v1",
        "editor": record.get("name", editor),
        "title": record.get("title"),
        "record": f"editors/{editor}",
        "counts": record.get("counts"),
        "sources": [{key: src.get(key) for key in ("label", "duration_s", "width", "height")} for src in record.get("sources", []) if isinstance(src, dict)],
        "profile": profile,
        "field_origin": origin,
        "missing": [name for name in PROFILE_FIELDS if origin[name] == "missing"],
        "legacy": [name for name in PROFILE_FIELDS if origin[name].endswith("(legacy)")],
        "rules": rules,
        "effects": effects,
        "overrides": "overrides.json" if (folder / "overrides.json").is_file() else None,
        "design": "design.json" if design else None,
        "used_objects": used_objects,
        "footage_warnings": warnings,
        "footage_measured": measured,
    }


def summary_lines(doc: dict) -> list[str]:
    """Short human listing of a planner-inputs document."""
    lines = [f"editor {doc['editor']}: {doc.get('title') or ''}".rstrip(),
             f"  rules: {len(doc['rules'])}  effects: {', '.join(e['name'] + ('' if e['usable'] else ' (' + str(e['why_not']) + ')') for e in doc['effects']) or 'none'}",
             f"  read first: {', '.join(doc['profile'].get('read_first') or []) or 'nothing'}"]
    for name in doc["legacy"]:
        lines.append(f"  legacy: {name} <- {doc['field_origin'][name]}")
    for text in doc.get("footage_warnings", []):
        lines.append(f"  footage: {text}")
    for name in doc["missing"]:
        lines.append(f"  missing: {name} (add design.json planner.{name}; the planner then reads it from the prose files)")
    return lines


def main(args: Any) -> int:
    """CLI entry point for ``editclone brief``."""
    import sys

    try:
        doc = planner_inputs(getattr(args, "library", None), args.editor, getattr(args, "recording", None))
    except (ProfileError, ValueError, OSError) as exc:
        print(f"editclone: {exc} / editör bulunamadı ya da okunamadı", file=sys.stderr)
        return 2
    text = json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
    if getattr(args, "out", None):
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8", newline="\n")
        for line in summary_lines(doc):
            print(line)
        print(out)
    elif getattr(args, "json", False):
        sys.stdout.write(text)
    else:
        for line in summary_lines(doc):
            print(line)
    return 0

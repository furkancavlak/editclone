from __future__ import annotations

import copy
import json
from pathlib import Path

from editclone import schema
from editclone.paths import schemas_dir


EXAMPLES = schemas_dir() / "examples"
SHA = "a" * 64


def example(name: str) -> dict:
    return json.loads((EXAMPLES / f"{name}.valid.json").read_text(encoding="utf-8"))


def write_json(path: Path, value: dict, schema_name: str | None = None) -> None:
    if schema_name is not None:
        assert schema.errors(value, schema_name) == []
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def event(
    event_id: str = "c01-e01",
    kind: str = "zoom",
    start_f: int = 40,
    end_f: int = 50,
) -> dict:
    evidence = [start_f, max(start_f + 1, end_f - 1)]
    if kind == "cut":
        evidence = [start_f - 1, start_f]
    return {
        "id": event_id,
        "kind": kind,
        "start_f": start_f,
        "end_f": end_f,
        "what": f"Observed {kind} event.",
        "from": {},
        "to": {},
        "motion": "instant" if kind == "cut" else "linear",
        "box_norm": None,
        "tied_to": {"type": "none"},
        "evidence_f": evidence,
        "confidence": 0.8,
        "unsure": "",
    }


def make_work(tmp_path: Path) -> tuple[Path, dict, dict]:
    work = tmp_path / "work"
    prepare = {
        "schema": "editmetry.prepare/v1",
        "source": {
            "path": "fixture.mp4",
            "sha256": SHA,
            "fps": 30.0,
            "width": 1080,
            "height": 1920,
            "frames": 600,
            "duration_s": 20.0,
            "has_audio": True,
        },
        "layout": {},
        "strips": [],
        "overview": [],
        "chunks": [{"id": "c01", "core_start_f": 0, "core_end_f": 600, "start_f": 0, "end_f": 600, "strips": [], "words": [0, 1], "attention": []}],
    }
    observation = {
        "schema": "editmetry.observations/v1",
        "source_sha256": SHA,
        "chunk": "c01",
        "start_f": 0,
        "end_f": 600,
        "observer": {"model": "watch-model", "pass": 1},
        "events": [event()],
        "notes": "",
    }
    write_json(work / "prepare.json", prepare)
    write_json(work / "measure" / "measure.json", example("measure"), "measure")
    write_json(work / "measure" / "words.json", example("words"), "words")
    write_json(work / "observations" / "c01.json", observation, "observations")
    return work, prepare, observation


STYLE = """## Summary
The edit is concise.
## Rhythm
Cuts carry the pace.
## Framing and motion
Motion is restrained.
## Text and captions
Captions stay readable.
## Sound
Sound supports changes.
## Structure
The opening states the point.
## Signature moves
Numbers receive a punch in.
## Never does
Effects do not stack.
## Open questions
Long-form behaviour is unknown.
"""


NOTES = """# Word slam

## What the editor does
Three words drop in.

## Where the editor uses it
- f40-76 on the hook number; trigger: a number in the first sentence.
"""


def make_library(tmp_path: Path) -> tuple[Path, Path, Path]:
    library = tmp_path / "library"
    editor = copy.deepcopy(example("editor"))
    rules = copy.deepcopy(example("rules"))
    timeline = copy.deepcopy(example("learned-timeline"))
    editor_dir = library / "editors" / editor["name"]
    effect = copy.deepcopy(example("effect"))
    effect_dir = library / "effects" / effect["name"]
    write_json(editor_dir / "editor.json", editor, "editor")
    write_json(editor_dir / "rules.json", rules, "rules")
    (editor_dir / "style.md").write_text(STYLE, encoding="utf-8", newline="\n")
    write_json(editor_dir / "timeline" / f"{SHA[:12]}.json", timeline, "learned-timeline")
    write_json(effect_dir / "effect.json", effect, "effect")
    (effect_dir / "recipe").mkdir(parents=True)
    (effect_dir / "recipe" / "apply.py").write_text("def make(ctx, placement):\n    raise NotImplementedError\n", encoding="utf-8")
    (effect_dir / "preview.mp4").write_bytes(b"preview")
    (effect_dir / "match.json").write_text('{"rounds": 3}', encoding="utf-8")
    (effect_dir / "notes.md").write_text(NOTES, encoding="utf-8", newline="\n")
    return library, editor_dir, effect_dir

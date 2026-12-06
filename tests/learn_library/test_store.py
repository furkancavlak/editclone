from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from editclone.library.store import check_library, check_record, editors, effects, export_record, main, root
from editclone.learn.verify import verify

from learn_library_helpers import SHA, STYLE, example, make_library

LOCAL = "C:" + "/Users/someone"   # a local path, built so the repository holds no literal user path


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")


def test_valid_editor_and_effect_records_and_listing(tmp_path: Path, capsys):
    library, editor_dir, effect_dir = make_library(tmp_path)
    assert check_record(editor_dir) == []
    assert check_record(effect_dir) == []
    assert verify(editor_dir) == []
    assert verify(effect_dir) == []
    assert [item["name"] for item in editors(library)] == ["sample-editor"]
    assert [item["name"] for item in effects(library)] == ["word-slam"]
    args = type("Args", (), {"action": "list", "library": str(library), "json": True, "record_dir": None})()
    assert main(args) == 0
    listing = json.loads(capsys.readouterr().out)
    assert [item["name"] for item in listing["editors"]] == ["sample-editor"]
    assert [item["name"] for item in listing["effects"]] == ["word-slam"]


@pytest.mark.parametrize("missing", ["editor.json", "rules.json", "style.md"])
def test_editor_requires_three_files(tmp_path: Path, missing: str):
    _library, editor_dir, _effect_dir = make_library(tmp_path)
    (editor_dir / missing).unlink()
    assert any(line.startswith(f"{missing}:") for line in check_record(editor_dir))


def test_editor_counts_match_rule_statuses(tmp_path: Path):
    _library, editor_dir, _effect_dir = make_library(tmp_path)
    editor = _load(editor_dir / "editor.json")
    editor["counts"]["candidate"] = 0
    _save(editor_dir / "editor.json", editor)
    assert "editor.json.counts: must equal statuses in rules.json" in check_record(editor_dir)


@pytest.mark.parametrize("target", ["editor", "rules", "folder"])
def test_editor_rule_and_folder_names_agree(tmp_path: Path, target: str):
    library, editor_dir, _effect_dir = make_library(tmp_path)
    if target == "editor":
        editor = _load(editor_dir / "editor.json")
        editor["name"] = "other-editor"
        _save(editor_dir / "editor.json", editor)
    elif target == "rules":
        rules = _load(editor_dir / "rules.json")
        rules["editor"] = "other-editor"
        _save(editor_dir / "rules.json", rules)
    else:
        moved = library / "editors" / "other-folder"
        editor_dir.rename(moved)
        editor_dir = moved
    problems = check_record(editor_dir)
    assert any("must equal" in line and ("name" in line or "editor" in line) for line in problems)


def test_editor_source_requires_matching_timeline(tmp_path: Path):
    _library, editor_dir, _effect_dir = make_library(tmp_path)
    (editor_dir / "timeline" / f"{SHA[:12]}.json").unlink()
    assert any("timeline/aaaaaaaaaaaa.json is required" in line for line in check_record(editor_dir))


def test_editor_timeline_sha_must_match(tmp_path: Path):
    _library, editor_dir, _effect_dir = make_library(tmp_path)
    path = editor_dir / "timeline" / f"{SHA[:12]}.json"
    timeline = _load(path)
    timeline["source"]["sha256"] = "b" * 64
    _save(path, timeline)
    assert any("source.sha256: must match" in line for line in check_record(editor_dir))


def test_editor_frames_seen_equals_frames(tmp_path: Path):
    _library, editor_dir, _effect_dir = make_library(tmp_path)
    path = editor_dir / "editor.json"
    editor = _load(path)
    editor["sources"][0]["frames_seen"] -= 1
    _save(path, editor)
    assert any("frames_seen: must equal frames" in line for line in check_record(editor_dir))


def test_rule_evidence_must_fit_named_source(tmp_path: Path):
    _library, editor_dir, _effect_dir = make_library(tmp_path)
    path = editor_dir / "rules.json"
    rules = _load(path)
    rules["rules"][0]["evidence"][0]["end_f"] = 301
    _save(path, rules)
    assert any("evidence[0].end_f: exceeds source frames" in line for line in check_record(editor_dir))


def test_style_headings_are_ordered(tmp_path: Path):
    _library, editor_dir, _effect_dir = make_library(tmp_path)
    (editor_dir / "style.md").write_text(STYLE.replace("## Rhythm", "## Sound", 1), encoding="utf-8")
    assert any("nine required headings" in line for line in check_record(editor_dir))


def test_style_headings_have_text(tmp_path: Path):
    _library, editor_dir, _effect_dir = make_library(tmp_path)
    (editor_dir / "style.md").write_text(STYLE.replace("## Rhythm\nCuts carry the pace.\n", "## Rhythm\n"), encoding="utf-8")
    assert "style.md: ## Rhythm must be followed by text" in check_record(editor_dir)


@pytest.mark.parametrize("record_kind", ["editor", "effect"])
def test_no_json_key_named_path(tmp_path: Path, record_kind: str):
    _library, editor_dir, effect_dir = make_library(tmp_path)
    record_dir = editor_dir if record_kind == "editor" else effect_dir
    filename = "editor.json" if record_kind == "editor" else "effect.json"
    doc = _load(record_dir / filename)
    doc["path"] = "forbidden.mp4"
    _save(record_dir / filename, doc)
    assert any("key named path is forbidden" in line for line in check_record(record_dir))


def test_effect_general_requires_all_six_passed(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    path = effect_dir / "effect.json"
    effect = _load(path)
    effect["generalization"]["tests"][0]["passed"] = False
    _save(path, effect)
    assert any("every test must pass" in line for line in check_record(effect_dir))


def test_accepted_effect_requires_recipe(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    shutil.rmtree(effect_dir / "recipe")
    assert "recipe: accepted effects require a recipe directory" in check_record(effect_dir)


def test_accepted_effect_cannot_be_not_reproducible(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    path = effect_dir / "effect.json"
    effect = _load(path)
    effect["class"] = "not_reproducible"
    _save(path, effect)
    assert any("accepted effects cannot be not_reproducible" in line for line in check_record(effect_dir))


def test_not_reproducible_effect_must_be_described(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    path = effect_dir / "effect.json"
    effect = _load(path)
    effect["class"] = "not_reproducible"
    effect["status"] = "draft"
    _save(path, effect)
    assert any("not_reproducible effects must be described" in line for line in check_record(effect_dir))


def test_not_reproducible_effect_has_no_recipe(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    path = effect_dir / "effect.json"
    effect = _load(path)
    effect["class"] = "not_reproducible"
    effect["status"] = "described"
    effect["generalization"]["verdict"] = "this_clip_only"
    _save(path, effect)
    assert "recipe: not_reproducible effects must not have a recipe" in check_record(effect_dir)
    shutil.rmtree(effect_dir / "recipe")
    (effect_dir / "preview.mp4").unlink()
    assert check_record(effect_dir) == []


def test_effect_defaults_validate_against_params(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    path = effect_dir / "effect.json"
    effect = _load(path)
    del effect["defaults"]["words"]
    _save(path, effect)
    assert any(line.startswith("effect.json.defaults:") for line in check_record(effect_dir))


def test_root_precedence(tmp_path: Path, monkeypatch):
    env_root = tmp_path / "env"
    explicit = tmp_path / "explicit"
    monkeypatch.delenv("EDITMETRY_LIBRARY", raising=False)
    monkeypatch.setenv("EDITCLONE_LIBRARY", str(env_root))
    assert root(str(explicit)) == explicit
    assert root() == env_root
    monkeypatch.delenv("EDITCLONE_LIBRARY")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert root() == tmp_path / "home" / "editclone-library"


def test_root_reads_the_first_names_setting_and_folder(tmp_path: Path, monkeypatch):
    """Settings and folders made under the product's first name keep working; nothing is moved."""
    monkeypatch.delenv("EDITCLONE_LIBRARY", raising=False)
    monkeypatch.setenv("EDITMETRY_LIBRARY", str(tmp_path / "old env"))
    assert root() == tmp_path / "old env"
    monkeypatch.setenv("EDITCLONE_LIBRARY", str(tmp_path / "new env"))
    assert root() == tmp_path / "new env"
    monkeypatch.delenv("EDITCLONE_LIBRARY")
    monkeypatch.delenv("EDITMETRY_LIBRARY")
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    (home / "editmetry-library").mkdir(parents=True)
    assert root() == home / "editmetry-library"
    (home / "editclone-library").mkdir()
    assert root() == home / "editclone-library"


def test_library_check_cli_exit_codes(tmp_path: Path):
    _library, editor_dir, _effect_dir = make_library(tmp_path)
    valid = type("Args", (), {"action": "check", "library": None, "json": False, "record_dir": str(editor_dir)})()
    assert main(valid) == 0
    rules_path = editor_dir / "rules.json"
    rules = _load(rules_path)
    rules["editor"] = "wrong"
    _save(rules_path, rules)
    assert main(valid) == 1
    missing = type("Args", (), {"action": "check", "library": str(tmp_path / "nowhere"), "json": False, "record_dir": None})()
    assert main(missing) == 2


def test_effect_needs_where_section(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    (effect_dir / "notes.md").write_text("# Word slam\n\n## What the editor does\nThree words.\n", encoding="utf-8")
    assert "notes.md: section '## Where the editor uses it' is required" in check_record(effect_dir)
    (effect_dir / "notes.md").write_text("## Where the editor uses it\n\n## Next\ntext\n", encoding="utf-8")
    assert any("must say where" in line for line in check_record(effect_dir))
    (effect_dir / "notes.md").unlink()
    assert "notes.md: file is required" in check_record(effect_dir)


@pytest.mark.parametrize("missing", ["preview.mp4", "match.json", "recipe/apply.py"])
def test_accepted_effect_needs_preview_match_and_entry_point(tmp_path: Path, missing: str):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    (effect_dir / missing).unlink()
    assert any(line.startswith(missing.split("/")[0]) for line in check_record(effect_dir))


def test_build_py_alone_is_only_accepted_where_apply_can_run_it(tmp_path: Path):
    """library check and the composer agree: build.py without apply.py works only through an engine adapter."""
    from editclone.apply.recipe import ADAPTER_NAMES, entry_point

    _library, _editor_dir, effect_dir = make_library(tmp_path)
    (effect_dir / "recipe" / "apply.py").unlink()
    (effect_dir / "recipe" / "build.py").write_text("def render_layer(p, hf, out):\n    pass\n", encoding="utf-8")
    problems = check_record(effect_dir)
    assert any(line.startswith("recipe: no apply entry point") for line in problems)
    assert entry_point(effect_dir, effect_dir.name)[0] is None
    adapter = effect_dir.parent / ADAPTER_NAMES[0]
    (adapter / "recipe").mkdir(parents=True)
    (adapter / "recipe" / "build.py").write_text("def render_layer(p, hf, out):\n    pass\n", encoding="utf-8")
    assert entry_point(adapter, adapter.name) == ("engine adapter", None)


def test_native_entry_point_must_define_make(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    (effect_dir / "recipe" / "apply.py").write_text("def build():\n    return None\n", encoding="utf-8")
    assert "recipe/apply.py: must define make(ctx, placement)" in check_record(effect_dir)
    (effect_dir / "recipe" / "apply.py").write_text("def make(ctx, placement):\n    return None\n", encoding="utf-8")
    assert check_record(effect_dir) == []


def test_described_is_only_for_not_reproducible(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    path = effect_dir / "effect.json"
    effect = _load(path)
    effect["status"] = "described"
    _save(path, effect)
    assert any("described is only for not_reproducible" in line for line in check_record(effect_dir))


def test_reference_media_must_stay_in_local_folders(tmp_path: Path):
    _library, editor_dir, effect_dir = make_library(tmp_path)
    (effect_dir / "frame-0051.jpg").write_bytes(b"jpg")
    assert any(line.startswith("frame-0051.jpg: media files belong") for line in check_record(effect_dir))
    (effect_dir / "frame-0051.jpg").unlink()
    for folder in ("evidence", "compare"):
        (effect_dir / folder).mkdir()
        (effect_dir / folder / "sheet.jpg").write_bytes(b"jpg")
        (effect_dir / folder / "notes.json").write_text('{"path": "%s/reference.mp4"}' % LOCAL, encoding="utf-8")
    assert check_record(effect_dir) == []


def test_absolute_paths_and_file_paths_are_refused_but_drawn_paths_are_fine(tmp_path: Path):
    _library, editor_dir, effect_dir = make_library(tmp_path)
    match_path = effect_dir / "match.json"
    _save(match_path, {"rounds": 3, "reference": LOCAL + "/clip.mp4"})
    assert "match.json.reference: absolute local paths are forbidden in library records" in check_record(effect_dir)
    _save(match_path, {"rounds": 3, "to": {"path": "staircase upward"}})
    assert check_record(effect_dir) == []
    _save(match_path, {"rounds": 3, "to": {"path": "clips/ref.mp4"}})
    assert any("key named path is forbidden" in line for line in check_record(effect_dir))


def test_editor_optional_files_and_effect_references(tmp_path: Path):
    library, editor_dir, effect_dir = make_library(tmp_path)
    seen = example("editor-effects")
    seen["seen"][0]["effect"] = "word-slam"
    _save(editor_dir / "effects.json", seen)
    _save(editor_dir / "overrides.json", {"schema": "editmetry.overrides/v1", "editor": "sample-editor",
                                          "overrides": [{"effect": "word-slam", "params": {"accent": "#FFFFFF"}}]})
    rules = _load(editor_dir / "rules.json")
    rules["rules"][0]["does"]["element"] = "effect:word-slam"
    _save(editor_dir / "rules.json", rules)
    assert check_record(editor_dir) == []
    assert check_library(library) == []
    seen["seen"][0]["effect"] = "smoke-reveal"
    seen["seen"][0]["end_f"] = 999
    _save(editor_dir / "effects.json", seen)
    rules["rules"][0]["does"]["element"] = "effect:missing-one"
    _save(editor_dir / "rules.json", rules)
    _save(editor_dir / "overrides.json", {"schema": "editmetry.overrides/v1", "editor": "other", "overrides": []})
    problems = check_record(editor_dir)
    assert "effects.json.seen[0].effect: effect 'smoke-reveal' is not in the library" in problems
    assert "effects.json.seen[0].end_f: exceeds source frames" in problems
    assert "rules.json.rules[0].does.element: effect 'missing-one' is not in the library" in problems
    assert "overrides.json.editor: must equal editor.json name" in problems
    assert any(line.startswith("editors/sample-editor: ") for line in check_library(library))


def test_whole_library_check_from_cli(tmp_path: Path, capsys):
    library, _editor_dir, effect_dir = make_library(tmp_path)
    args = type("Args", (), {"action": "check", "library": str(library), "json": False, "record_dir": None})()
    assert main(args) == 0
    (effect_dir / "preview.mp4").unlink()
    assert main(args) == 1
    assert "effects/word-slam: preview.mp4" in capsys.readouterr().out


def test_export_leaves_out_evidence_and_compare(tmp_path: Path):
    _library, _editor_dir, effect_dir = make_library(tmp_path)
    for folder in ("evidence", "compare", "recipe/__pycache__"):
        (effect_dir / folder).mkdir(parents=True)
        (effect_dir / folder / "frame.jpg").write_bytes(b"reference pixels")
    (effect_dir / "recipe" / "build.py").write_text('HF = r"%s/tools/hf.mjs"\n' % LOCAL, encoding="utf-8")
    target, warnings = export_record(effect_dir, tmp_path / "share")
    files = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
    assert files == ["effect.json", "match.json", "notes.md", "preview.mp4", "recipe/apply.py", "recipe/build.py"]
    assert warnings == ["recipe/build.py: mentions an absolute local path; review before sharing"]
    with pytest.raises(ValueError, match="already exists"):
        export_record(effect_dir, tmp_path / "share")
    (effect_dir / "notes.md").unlink()
    with pytest.raises(ValueError, match="not valid"):
        export_record(effect_dir, tmp_path / "share2")

"""Editor profiles: the planner reads taste only from the chosen editor (contracts section 24)."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from editmetry import cli
from editmetry.apply.compose import choose_editor
from editmetry.library import profile
from editmetry.library.store import check_library
from editmetry.paths import repo_root

FIXTURE = repo_root() / "tests" / "fixtures" / "profiles" / "library"
OPPOSITE = "mono-cut-editor"

# The taste of the first learned editor (a warm, sunlit page world with light leaks and zoom settles). None of it may
# reach a planner working for another editor, and none of it may sit in the editor-independent briefs.
FIRST_EDITOR_TASTE = [
    r"sun", r"sunny", r"sunlit", r"cream", r"orange", r"warm", r"light[ -]leak", r"leak", r"settle[ -]?out", r"settle",
    r"push[ -]in", r"halo", r"paper", r"page world", r"chest", r"glossy", r"1\.5 s", r"last third", r"two-size",
    r"card-list-page", r"path-metaphor-page", r"e-commerce", r"punch window", r"face first", r"ink",
]


def _hits(text: str) -> list[str]:
    return [word for word in FIRST_EDITOR_TASTE if re.search(r"\b" + word + r"\b", text, re.IGNORECASE)]


def test_fixture_profile_is_a_valid_library():
    assert check_library(FIXTURE) == []


def test_opposite_profile_inputs_carry_none_of_the_first_editors_taste():
    doc = profile.planner_inputs(FIXTURE, OPPOSITE)
    assert doc["schema"] == "editmetry.planner-inputs/v1"
    assert doc["editor"] == OPPOSITE
    assert doc["missing"] == [] and doc["legacy"] == []
    assert doc["profile"]["alphabet"] == ["mono-grade", "hard_cut"]
    assert [s["id"] for s in doc["profile"]["surfaces"]] == ["speaker_full_frame", "black_word_card"]
    assert doc["used_objects"] == {"file": "used-objects.json", "objects": ["the word 'clock'"], "rejected": []}
    assert [(e["name"], e["usable"]) for e in doc["effects"]] == [("mono-grade", False)]
    assert _hits(json.dumps(doc, ensure_ascii=False)) == []


@pytest.mark.parametrize("brief", ["skill/references/apply-planner.md", "skill/SKILL.md"])
def test_briefs_hold_no_editor_taste(brief: str):
    assert _hits((repo_root() / brief).read_text(encoding="utf-8")) == []


def test_inputs_are_deterministic():
    first = profile.planner_inputs(FIXTURE, OPPOSITE)
    assert json.dumps(first, sort_keys=True) == json.dumps(profile.planner_inputs(FIXTURE, OPPOSITE), sort_keys=True)


def test_legacy_design_keys_are_read_and_reported(tmp_path: Path):
    library = tmp_path / "lib"
    shutil.copytree(FIXTURE, library)
    record = library / "editors" / OPPOSITE
    design = json.loads((record / "design.json").read_text(encoding="utf-8"))
    planner = design.pop("planner")
    design.update(recipe_new_scene=planner["thinking_order"], simplicity=planner["budget"], never=planner["never"],
                  word_to_move=[{"word_type": job} for job in planner["sentence_jobs"]], rhythm={"rules": planner["structure"]})
    (record / "design.json").write_text(json.dumps(design), encoding="utf-8")
    (record / "used-objects.json").rename(record / "kullanilan-nesneler.json")
    doc = profile.planner_inputs(library, OPPOSITE)
    assert doc["profile"]["thinking_order"] == planner["thinking_order"]
    assert doc["profile"]["sentence_jobs"] == planner["sentence_jobs"]
    assert doc["profile"]["read_first"] == ["style.md", "why.md"]
    assert set(doc["legacy"]) == {"read_first", "thinking_order", "sentence_jobs", "structure", "budget", "never"}
    assert set(doc["missing"]) == {"surfaces", "alphabet", "reference_content", "assets", "checks"}
    assert doc["used_objects"]["file"] == "kullanilan-nesneler.json"


def test_unknown_editor_names_the_ones_that_exist():
    with pytest.raises(profile.ProfileError, match=r"editors: mono-cut-editor"):
        profile.planner_inputs(FIXTURE, "no-such-editor")


def test_brief_cli_writes_the_inputs(tmp_path: Path, capsys):
    out = tmp_path / "rec dir İ" / "planner-inputs.json"
    assert cli.main(["brief", "--editor", OPPOSITE, "--library", str(FIXTURE), "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["editor"] == OPPOSITE
    assert cli.main(["brief", "--editor", "nobody", "--library", str(FIXTURE)]) == 2
    assert "nobody" in capsys.readouterr().err


def test_apply_editor_choice_must_agree_with_the_plan():
    assert choose_editor({"editor": OPPOSITE}, FIXTURE, None) == OPPOSITE
    assert choose_editor({"editor": None}, FIXTURE, OPPOSITE) == OPPOSITE
    assert choose_editor({}, FIXTURE, None) is None
    with pytest.raises(ValueError, match="does not match"):
        choose_editor({"editor": OPPOSITE}, FIXTURE, "another-editor")
    with pytest.raises(ValueError, match="not in the library"):
        choose_editor({}, FIXTURE, "another-editor")


def test_planner_inputs_match_their_schema_and_library_check_reads_the_profile(tmp_path: Path):
    from editmetry import schema

    assert schema.errors(profile.planner_inputs(FIXTURE, OPPOSITE), "planner-inputs") == []
    library = tmp_path / "lib"
    shutil.copytree(FIXTURE, library)
    design = library / "editors" / OPPOSITE / "design.json"
    doc = json.loads(design.read_text(encoding="utf-8"))
    doc["planner"]["surfaces"] = [{"use_for": ["statement"]}]
    design.write_text(json.dumps(doc), encoding="utf-8")
    assert any(line.startswith(f"editors/{OPPOSITE}: design.json.planner.surfaces[0]") for line in check_library(library))

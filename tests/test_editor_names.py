import json
from pathlib import Path

from editmetry.library.profile import editor_dir, resolve_editor


def _make(lib: Path, slug: str, title: str, aliases: list[str]) -> None:
    d = lib / "editors" / slug
    d.mkdir(parents=True)
    (d / "editor.json").write_text(json.dumps({"name": slug, "title": title, "aliases": aliases}), encoding="utf-8")


def test_resolve_by_id_title_alias(tmp_path: Path) -> None:
    _make(tmp_path, "kivilcim", "Kıvılcım", ["Kıvo"])
    _make(tmp_path, "gece", "Gece", [])
    assert resolve_editor(tmp_path, "kivilcim") == "kivilcim"
    assert resolve_editor(tmp_path, "KIVILCIM") == "kivilcim"
    assert resolve_editor(tmp_path, "kıvılcım") == "kivilcim"
    assert resolve_editor(tmp_path, "kivo") == "kivilcim"
    assert resolve_editor(tmp_path, "Gece") == "gece"
    assert editor_dir(tmp_path, "Kıvılcım").name == "kivilcim"


def test_unknown_name_unchanged(tmp_path: Path) -> None:
    _make(tmp_path, "gece", "Gece", [])
    assert resolve_editor(tmp_path, "yok") == "yok"

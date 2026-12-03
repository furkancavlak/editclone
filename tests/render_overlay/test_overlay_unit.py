from __future__ import annotations

import copy
import json
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

from editmetry.render import overlay
from tests.render_overlay.helpers import timeline_12


_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360606060000000050001a5f645400000000049454e44ae426082"
)


def test_build_project_and_srt_turkish(tmp_path: Path) -> None:
    from editmetry.render.compose import write_srt

    timeline, _ = timeline_12()
    project = overlay.build_project(timeline, tmp_path / "proje Türkçe")
    index = project / "index.html"
    assert index.is_file()
    html = index.read_text(encoding="utf-8")
    assert 'data-duration="10"' in html
    assert 'data-no-timeline' in html
    assert "{{WIDTH}}" not in html
    assert "toLocaleUpperCase(\"tr\")" in (index.parent / "captions.js").read_text(encoding="utf-8")
    assert "requestAnimationFrame" not in (index.parent / "runtime.js").read_text(encoding="utf-8")
    srt = write_srt(timeline, tmp_path / "çıktı klasörü" / "captions.srt")
    text = srt.read_text(encoding="utf-8")
    assert text.count(" --> ") == 12
    assert "IŞIĞI ÇÖZDÜĞÜMÜZ İÇİN" in text
    assert "00:00:02,200 --> 00:00:02,800" in text


def test_ranges_cache_and_selective_invalidation(tmp_path: Path, monkeypatch) -> None:
    timeline, words = timeline_12()
    cache_dir = tmp_path / "ön bellek"
    monkeypatch.setenv("EDITMETRY_CACHE", str(cache_dir))
    monkeypatch.setattr(overlay, "_hyperframes_cli", lambda: Path(__file__))
    monkeypatch.setattr(overlay, "_hyperframes_version", lambda _path: "0.10.10")
    calls: list[list[str]] = []

    def fake_tool(name: str) -> str:
        assert name == "node"
        return "node"

    def fake_run(command, **_kwargs):
        argv = [str(item) for item in command]
        calls.append(argv)
        output = Path(argv[argv.index("--output") + 1])
        output.mkdir(parents=True)
        start = float(argv[argv.index("--start") + 1])
        end = float(argv[argv.index("--end") + 1])
        count = round((end - start) * 30)
        for frame in range(1, count + 1):
            (output / f"frame_{frame:06d}.png").write_bytes(_PNG)
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(overlay.proc, "tool", fake_tool)
    monkeypatch.setattr(overlay.proc, "run", fake_run)
    first = overlay.render_overlay(timeline, words, tmp_path / "çıktı klasörü")
    assert [(piece["start_f"], piece["end_f"]) for piece in first] == [(0, 128), (180, 300)]
    assert [piece["cached"] for piece in first] == [False, False]
    assert len(calls) == 2

    second = overlay.render_overlay(timeline, words, tmp_path / "çıktı klasörü")
    assert [piece["cached"] for piece in second] == [True, True]
    assert len(calls) == 2

    changed = copy.deepcopy(timeline)
    changed["captions"][8]["words"][0]["text"] = "değişti"
    third = overlay.render_overlay(changed, words, tmp_path / "çıktı klasörü")
    assert [piece["cached"] for piece in third] == [True, False]
    assert len(calls) == 3
    assert all(Path(piece["dir"]).is_dir() for piece in third)


def test_project_data_is_deterministic(tmp_path: Path) -> None:
    timeline, _ = timeline_12()
    first = overlay.build_project(timeline, tmp_path / "one")
    second = overlay.build_project(timeline, tmp_path / "two")
    assert (first / "timeline-data.js").read_bytes() == (second / "timeline-data.js").read_bytes()
    embedded = (first / "timeline-data.js").read_text(encoding="utf-8")
    payload = embedded.removeprefix("window.EDITMETRY_TIMELINE=").removesuffix(";\n")
    assert json.loads(payload)["captions"][3]["words"][0]["text"] == "ışığı"


def test_main_missing_plan_is_bilingual(tmp_path: Path, capsys) -> None:
    from editmetry.render.compose import main

    code = main(
        Namespace(
            plan_json=str(tmp_path / "missing.json"),
            out=str(tmp_path / "out"),
            no_overlay=False,
            draft=False,
        )
    )
    assert code == 2
    error = capsys.readouterr().err
    assert "plan file does not exist" in error
    assert "plan dosyası bulunamadı" in error

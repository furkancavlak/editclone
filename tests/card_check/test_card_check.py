from __future__ import annotations

import copy
import json
import shutil
from argparse import Namespace
from pathlib import Path
from statistics import median

import pytest

from editmetry import cli, schema
from editmetry.card.build import build_card
from editmetry.check import report
from editmetry.check.compare import FLOORS, compare, metrics
from editmetry.check.controls import run_controls, tolerances_from
from tests.card_check.truth_measure import from_truth, measure_fn_for
from tests.fixtures.make_fixture import build


@pytest.fixture(scope="session")
def fixture_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("card-check-fixtures")
    build(directory, "all", (540, 960))
    return directory


def _measure(directory: Path, variant: str = "base") -> dict:
    return from_truth(directory / f"{variant}.truth.json")


def _dropped(items: list[dict]) -> list[str]:
    return [item["id"] for item in items if not item["in_range"]]


@pytest.mark.slow
def test_metrics_match_fixture_truth_by_hand(fixture_dir: Path) -> None:
    truth = json.loads((fixture_dir / "base.truth.json").read_text(encoding="utf-8"))
    measure = _measure(fixture_dir)
    found = metrics(measure)

    shot_lengths = [(item["end_f"] - item["start_f"]) / truth["fps"] for item in truth["shots"]]
    caption_words = [len(item["words"]) for item in truth["caption_groups"]]
    caption_seconds = sum(item["end_f"] - item["start_f"] for item in truth["caption_groups"]) / truth["fps"]
    silence_lengths = [item["end_s"] - item["start_s"] for item in measure["speech"]["silences"]]
    ordered_gaps = sorted(silence_lengths)
    p90_position = (len(ordered_gaps) - 1) * 0.9
    lower = int(p90_position)
    expected_gap_p90 = ordered_gaps[lower] * (1 - (p90_position - lower)) + ordered_gaps[min(lower + 1, len(ordered_gaps) - 1)] * (p90_position - lower)

    assert found["cuts_per_10s"] == 3.5
    assert found["shot_len_median"] == median(shot_lengths) == 2.5
    assert found["zooms_per_10s"] == 1.0
    assert found["zoom_scale_median"] == pytest.approx(1.09)
    assert found["sfx_per_10s"] == 1.5
    assert found["caption_words_per_group"] == median(caption_words)
    assert found["caption_coverage"] == pytest.approx(
        min(1.0, caption_seconds / measure["speech"]["spoken_s"])
    )
    assert found["speech_gap_p90"] == pytest.approx(expected_gap_p90)


@pytest.mark.slow
def test_compare_fixture_variants_drop_expected_metrics(fixture_dir: Path) -> None:
    base = _measure(fixture_dir)
    assert _dropped(compare(base, base, FLOORS)) == []
    for variant in ("no_zoom", "no_captions", "no_sfx"):
        truth = json.loads((fixture_dir / f"{variant}.truth.json").read_text(encoding="utf-8"))
        assert _dropped(compare(base, _measure(fixture_dir, variant), FLOORS)) == truth["expect"]["dropped_metrics"]
    degraded_truth = json.loads((fixture_dir / "degraded.truth.json").read_text(encoding="utf-8"))
    degraded_drops = set(_dropped(compare(base, _measure(fixture_dir, "degraded"), FLOORS)))
    assert set(degraded_truth["expect"]["dropped_metrics"]) <= degraded_drops


def test_tolerances_are_three_times_deviation_with_floors() -> None:
    ref = {metric_id: 1.0 for metric_id in FLOORS}
    out = dict(ref)
    out["cuts_per_10s"] = 1.2
    out["zoom_scale_median"] = 1.001
    found = tolerances_from(ref, out)
    assert found["cuts_per_10s"] == pytest.approx(0.6)
    assert found["zoom_scale_median"] == FLOORS["zoom_scale_median"]
    assert found["speech_gap_p90"] == FLOORS["speech_gap_p90"]


@pytest.mark.slow
def test_build_card_is_valid_and_suppresses_single_zoom(fixture_dir: Path) -> None:
    base = _measure(fixture_dir)
    card = build_card(base)
    assert schema.errors(card, "style-card") == []
    assert card["pacing"]["cuts_per_10s"]["value"] == 3.5
    assert card["pacing"]["cuts_per_10s"]["n"] == 7
    assert card["motion"]["zoom_scale"]["value"] == pytest.approx(1.09)
    assert card["motion"]["zoom_scale"]["n"] == 2
    assert build_card(_measure(fixture_dir, "no_captions"))["captions"]["present"]["value"] is False

    one_zoom = copy.deepcopy(base)
    one_zoom["motion"] = one_zoom["motion"][:1]
    single_card = build_card(one_zoom)
    assert single_card["motion"]["zoom_scale"]["n"] == 0
    assert single_card["motion"]["zoom_scale"]["value"] == 0.0
    assert [item["kind"] for item in single_card["examples"]] == ["zoom"]


@pytest.mark.slow
def test_controls_pass_reencode_and_detect_right_and_wrong_ablation(fixture_dir: Path, tmp_path: Path) -> None:
    base = _measure(fixture_dir)
    result = run_controls(
        fixture_dir / "base.mp4",
        base,
        tmp_path,
        measure_fn_for(fixture_dir),
        ablations={
            "no_zoom": (fixture_dir / "no_zoom.mp4", ["zooms_per_10s", "zoom_scale_median"]),
            "wrong": (fixture_dir / "no_zoom.mp4", ["sfx_per_10s"]),
        },
    )
    assert result["controls"]["self"]["passed"] is True
    assert result["controls"]["reencode"]["passed"] is True
    assert result["controls"]["ablation"][0]["passed"] is True
    assert result["controls"]["ablation"][1]["passed"] is False
    assert "zooms_per_10s" in result["controls"]["ablation"][1]["detail"]
    assert "sfx_per_10s" in result["controls"]["ablation"][1]["detail"]


@pytest.mark.slow
def test_check_command_writes_valid_report(fixture_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out_dir = tmp_path / "run"
    out_dir.mkdir()
    shutil.copyfile(fixture_dir / "base.mp4", out_dir / "final.mp4")
    ref_measure = _measure(fixture_dir)
    ref_measure["source"]["path"] = str(tmp_path / "missing-reference.mp4")
    ref_path = tmp_path / "ref-measure.json"
    ref_path.write_text(json.dumps(ref_measure, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(report, "_MEASURE_FN", measure_fn_for(fixture_dir))

    assert cli.main(["check", str(out_dir), "--ref", str(ref_path)]) == 0
    report_obj = json.loads((out_dir / "quality-report.json").read_text(encoding="utf-8"))
    assert schema.errors(report_obj, "quality-report") == []
    assert (out_dir / "out-measure" / "measure.json").is_file()


@pytest.mark.slow
def test_card_command_and_missing_input(fixture_dir: Path, tmp_path: Path) -> None:
    measure_path = tmp_path / "measure.json"
    measure_path.write_text(json.dumps(_measure(fixture_dir), ensure_ascii=False), encoding="utf-8")
    card_path = tmp_path / "style-card.json"
    assert cli.main(["card", str(measure_path), "--out", str(card_path)]) == 0
    assert schema.errors(json.loads(card_path.read_text(encoding="utf-8")), "style-card") == []
    assert cli.main(["card", str(tmp_path / "missing.json"), "--out", str(card_path)]) == 2


@pytest.mark.slow
def test_report_notes_untransferable_tempo(fixture_dir: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "tempo"
    out_dir.mkdir()
    shutil.copyfile(fixture_dir / "base.mp4", out_dir / "final.mp4")
    ref_measure = _measure(fixture_dir)
    ref_measure["source"]["path"] = str(tmp_path / "unavailable.mp4")
    ref_path = tmp_path / "reference.json"
    ref_path.write_text(json.dumps(ref_measure, ensure_ascii=False), encoding="utf-8")

    path = report.build_report(out_dir, ref_path, measure_fn_for(fixture_dir, wps_factor=1.5))
    obj = json.loads(path.read_text(encoding="utf-8"))
    assert [note["issue"] for note in obj["notes"]] == ["tempo_not_transferable"]
    assert obj["notes"][0]["suggestion"] is True

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from editclone.measure import motion, shots, text
from tests.fixtures.make_fixture import build


pytestmark = pytest.mark.slow


def _load_fixture(root: Path, variant: str, size: tuple[int, int]) -> tuple[Path, dict, dict]:
    truth_path = build(root, variant, size)
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    video = truth_path.with_name(f"{variant}.mp4")
    info = {
        "fps": truth["fps"],
        "width": truth["width"],
        "height": truth["height"],
        "frames": truth["frames"],
    }
    return video, truth, info


def _box_iou(first: list[float], second: list[float]) -> float:
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    intersection_w = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    intersection_h = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    intersection = intersection_w * intersection_h
    union = aw * ah + bw * bh - intersection
    return intersection / union if union else 0.0


def _range_overlap(truth: dict, measured: dict) -> float:
    overlap = max(
        0,
        min(truth["end_f"], measured["end_f"])
        - max(truth["start_f"], measured["start_f"]),
    )
    return overlap / (truth["end_f"] - truth["start_f"])


@pytest.fixture(scope="module")
def fixtures_540(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[Path, dict, dict]]:
    root = tmp_path_factory.mktemp("picture-540")
    return {
        variant: _load_fixture(root, variant, (540, 960))
        for variant in ("base", "no_zoom", "no_captions", "degraded")
    }


def test_cuts_match_truth_without_false_positives(
    fixtures_540: dict[str, tuple[Path, dict, dict]],
) -> None:
    for variant in ("base", "no_captions", "degraded"):
        video, truth, info = fixtures_540[variant]
        measured = shots.detect(video, info)
        assert len(measured) == len(truth["shots"])
        for actual, expected in zip(measured, truth["shots"], strict=True):
            assert actual["i"] == expected["i"]
            assert abs(actual["start_f"] - expected["start_f"]) <= 1
            assert abs(actual["end_f"] - expected["end_f"]) <= 1
            assert 0.0 <= actual["conf"] <= 1.0


def test_motion_matches_zoom_truth_and_rejects_static_video(
    fixtures_540: dict[str, tuple[Path, dict, dict]],
) -> None:
    video, truth, info = fixtures_540["base"]
    measured_shots = shots.detect(video, info)
    measured = motion.detect(video, measured_shots, info)
    assert {entry["shot"] for entry in measured} == {1, 4}
    assert len(measured) == len(truth["motion"])
    for expected in truth["motion"]:
        actual = next(entry for entry in measured if entry["shot"] == expected["shot"])
        assert actual["kind"] == expected["kind"]
        assert actual["scale_to"] == pytest.approx(expected["scale_to"], abs=0.02)
        assert actual["start_f"] == pytest.approx(expected["start_f"], abs=2)
        assert actual["end_f"] == pytest.approx(expected["end_f"], abs=2)

    static_video, _, static_info = fixtures_540["no_zoom"]
    static_shots = shots.detect(static_video, static_info)
    assert motion.detect(static_video, static_shots, static_info) == []


def test_text_boxes_and_ranges_match_truth(
    fixtures_540: dict[str, tuple[Path, dict, dict]],
) -> None:
    video, truth, info = fixtures_540["base"]
    measured_shots = shots.detect(video, info)
    measured = text.detect(video, measured_shots, info)
    matched_captions = 0
    caption_count = sum(entry["kind"] == "caption" for entry in truth["text"])
    for expected in truth["text"]:
        matches = [entry for entry in measured if entry["kind"] == expected["kind"]]
        assert matches
        best = max(
            matches,
            key=lambda entry: _box_iou(expected["box_norm"], entry["box_norm"])
            * _range_overlap(expected, entry),
        )
        if expected["kind"] == "title":
            assert _box_iou(expected["box_norm"], best["box_norm"]) >= 0.7
            assert _range_overlap(expected, best) >= 0.8
        elif (
            _box_iou(expected["box_norm"], best["box_norm"]) >= 0.7
            and _range_overlap(expected, best) >= 0.8
        ):
            matched_captions += 1
    assert matched_captions / caption_count >= 0.9

    blank_video, _, blank_info = fixtures_540["no_captions"]
    blank_shots = shots.detect(blank_video, blank_info)
    assert text.detect(blank_video, blank_shots, blank_info) == []


def test_caption_groups_count_truth_derived_words(
    fixtures_540: dict[str, tuple[Path, dict, dict]],
) -> None:
    video, truth, info = fixtures_540["base"]
    measured_text = text.detect(video, shots.detect(video, info), info)
    words: list[dict] = []
    for group in truth["caption_groups"]:
        count = len(group["words"])
        span = group["end_f"] - group["start_f"]
        for index, token in enumerate(group["words"]):
            start_f = group["start_f"] + span * index / count
            end_f = group["start_f"] + span * (index + 1) / count
            words.append(
                {
                    "text": token,
                    "start_s": start_f / info["fps"],
                    "end_s": end_f / info["fps"],
                }
            )
    groups = text.caption_groups(measured_text, words, info)
    correct = 0
    for expected in truth["caption_groups"]:
        matching = [
            group
            for group in groups
            if group["start_f"] == expected["start_f"]
            and group["end_f"] == expected["end_f"]
        ]
        if matching and matching[0]["n_words"] == len(expected["words"]):
            correct += 1
    assert correct / len(truth["caption_groups"]) >= 0.9


def test_detectors_are_deterministic(
    fixtures_540: dict[str, tuple[Path, dict, dict]],
) -> None:
    video, _, info = fixtures_540["base"]

    def run() -> tuple[list[dict], list[dict], list[dict]]:
        measured_shots = shots.detect(video, info)
        return (
            measured_shots,
            motion.detect(video, measured_shots, info),
            text.detect(video, measured_shots, info),
        )

    assert run() == run()


def test_full_resolution_speed_under_25_seconds(tmp_path: Path) -> None:
    video, truth, info = _load_fixture(tmp_path, "base", (1080, 1920))
    started = time.perf_counter()
    measured_shots = shots.detect(video, info)
    shots_elapsed = time.perf_counter() - started
    motion_started = time.perf_counter()
    measured_motion = motion.detect(video, measured_shots, info)
    motion_elapsed = time.perf_counter() - motion_started
    text_started = time.perf_counter()
    measured_text = text.detect(video, measured_shots, info)
    text_elapsed = time.perf_counter() - text_started
    assert shots_elapsed + motion_elapsed + text_elapsed < 25.0
    assert [entry["start_f"] for entry in measured_shots] == [
        entry["start_f"] for entry in truth["shots"]
    ]
    assert len(measured_motion) == len(truth["motion"])
    for expected in truth["motion"]:
        actual = next(entry for entry in measured_motion if entry["shot"] == expected["shot"])
        assert actual["scale_to"] == pytest.approx(expected["scale_to"], abs=0.02)
        assert actual["start_f"] == pytest.approx(expected["start_f"], abs=2)
        assert actual["end_f"] == pytest.approx(expected["end_f"], abs=2)
    matched = 0
    for expected in truth["text"]:
        matches = [entry for entry in measured_text if entry["kind"] == expected["kind"]]
        best = max(
            matches,
            key=lambda entry: _box_iou(expected["box_norm"], entry["box_norm"])
            * _range_overlap(expected, entry),
        )
        if (
            _box_iou(expected["box_norm"], best["box_norm"]) >= 0.7
            and _range_overlap(expected, best) >= 0.8
        ):
            matched += 1
    assert matched / len(truth["text"]) >= 0.9

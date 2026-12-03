from __future__ import annotations

import argparse
import copy
import json
import random
from pathlib import Path

import cv2
import numpy as np
import pytest

from editmetry import schema
from editmetry.learn import frames as frame_module
from editmetry.learn import prepare as prepare_module
from editmetry.learn import tiles
from tests.fixtures.make_fixture import BASE_SHOT_STARTS, build
from tests.learn_prepare.learn_prepare_helpers import (
    decode_frame,
    prepare_fixture,
    psnr,
    read_image,
    read_json,
    strip_picture,
)


@pytest.fixture(scope="module")
def prepared_base(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, dict]:
    root = tmp_path_factory.mktemp("learn-prepare-base")
    truth_path = build(root, "base", (540, 960))
    video = truth_path.with_name("base.mp4")
    work = root / "work"
    result, _ = prepare_fixture(video, truth_path, work)
    return video, work, read_json(result)


@pytest.mark.slow
def test_prepare_schema_exact_coverage_and_layout(prepared_base: tuple[Path, Path, dict]) -> None:
    _, work, document = prepared_base
    assert schema.errors(document, "prepare") == []
    assert len(document["strips"]) == 150
    assert document["strips"][0]["start_f"] == 0
    assert document["strips"][-1]["end_f"] == 600
    assert sum(item["end_f"] - item["start_f"] for item in document["strips"]) == 600
    assert sum(item["end_f"] - item["start_f"] for item in document["overview"]) == 600
    assert sum(item["core_end_f"] - item["core_start_f"] for item in document["chunks"]) == 600
    assert all((work / item["image"]).is_file() and (work / item["diff"]).is_file() for item in document["strips"])


@pytest.mark.slow
def test_right_frame_is_under_right_label(prepared_base: tuple[Path, Path, dict]) -> None:
    video, work, document = prepared_base
    rng = random.Random(20261203)
    cut_neighbours = [cut - offset for cut in BASE_SHOT_STARTS[1:] for offset in range(1, 8)]
    chosen = rng.sample(cut_neighbours, 12)
    matching: list[float] = []
    shifted: list[float] = []
    for frame_number in chosen:
        tile = strip_picture(work, document, frame_number)
        native = decode_frame(video, frame_number)
        expected = cv2.resize(
            native,
            (document["layout"]["tile_w"], document["layout"]["tile_h"]),
            interpolation=cv2.INTER_LANCZOS4,
        )
        wrong = cv2.resize(
            decode_frame(video, frame_number + 8),
            (document["layout"]["tile_w"], document["layout"]["tile_h"]),
            interpolation=cv2.INTER_LANCZOS4,
        )
        matching.append(psnr(tile, expected))
        shifted.append(psnr(tile, wrong))
    assert min(matching) >= 30.0
    assert sum(value < 20.0 for value in shifted) >= 10


@pytest.mark.slow
def test_labels_padding_and_difference_tiles(prepared_base: tuple[Path, Path, dict]) -> None:
    _, work, document = prepared_base
    layout = document["layout"]
    for record in document["strips"]:
        image = read_image(work / record["image"])
        for frame_number in range(record["start_f"], record["end_f"]):
            slot = frame_number - record["start_f"]
            row, col = divmod(slot, layout["cols"])
            band = image[
                row * (layout["tile_h"] + layout["label_h"]) : row * (layout["tile_h"] + layout["label_h"]) + layout["label_h"],
                col * layout["tile_w"] : (col + 1) * layout["tile_w"],
            ]
            assert np.any(band > 240)
    pictures = [np.full((10, 16, 3), 100, dtype=np.uint8) for _ in range(3)]
    padded = tiles.strip(pictures, [0, 1, 2], 30.0, cols=4, rows=1, label_h=8)
    assert np.count_nonzero(padded[:, 3 * 16 :]) == 0
    assert tiles.label_text(123, 30.0) == "f 000123  4.100 s"

    brightness: list[float] = []
    for record in document["strips"]:
        image = read_image(work / record["diff"])
        for frame_number in range(record["start_f"], record["end_f"]):
            slot = frame_number - record["start_f"]
            row, col = divmod(slot, layout["cols"])
            x = col * layout["tile_w"]
            y = row * (layout["tile_h"] + layout["label_h"]) + layout["label_h"]
            tile = image[y : y + layout["tile_h"], x : x + layout["tile_w"]]
            brightness.append(float(np.mean(tile)))
    median = float(np.median(brightness))
    assert np.max(strip_picture(work, document, 0, diff=True)) <= 2
    for cut in BASE_SHOT_STARTS[1:]:
        assert brightness[cut] >= 5.0 * median


def test_chunks_snap_cover_and_words() -> None:
    strips = [
        {"id": f"s{index + 1:06d}", "start_f": index * 4, "end_f": (index + 1) * 4}
        for index in range(150)
    ]
    measurement = {
        "source": {"frames": 600, "fps": 30.0},
        "shots": [
            {"start_f": start, "end_f": end}
            for start, end in zip(BASE_SHOT_STARTS, (*BASE_SHOT_STARTS[1:], 600))
        ],
        "motion": [],
        "text": [],
        "audio": None,
    }
    words = [
        {"i": 0, "start_s": 0.5, "end_s": 1.0},
        {"i": 1, "start_s": 7.5, "end_s": 8.5},
        {"i": 2, "start_s": 18.0, "end_s": 18.5},
    ]
    chunks = prepare_module._chunks(measurement, words, strips, 8.0, 4)
    assert [(item["core_start_f"], item["core_end_f"]) for item in chunks] == [
        (0, 208),
        (208, 420),
        (420, 600),
    ]
    assert all(item["core_end_f"] % 4 == 0 for item in chunks[:-1])
    assert all(item["start_f"] <= item["core_start_f"] < item["core_end_f"] <= item["end_f"] for item in chunks)
    cuts = [hint["start_f"] for chunk in chunks for hint in chunk["attention"] if hint["kind"] == "cut"]
    assert cuts == list(BASE_SHOT_STARTS[1:])
    assert [item["words"] for item in chunks] == [[0, 1], [1, 1], [2, 2]]


def test_landscape_narrow_layout_and_schema_cross_checks() -> None:
    landscape = tiles.strip_layout(960, 540)
    assert (landscape["cols"], landscape["rows"], landscape["tile_w"]) == (2, 2, 768)
    assert max(landscape["strip_w"], landscape["strip_h"]) <= 1568
    narrow = tiles.strip_layout(320, 568)
    assert narrow["tile_w"] == 320

    valid = json.loads((Path("schemas/examples/prepare.valid.json")).read_text(encoding="utf-8"))
    broken = copy.deepcopy(valid)
    broken["overview"][0]["start_f"] = 1
    assert any("overview[0].start_f" in line for line in schema.errors(broken, "prepare"))
    broken = copy.deepcopy(valid)
    broken["chunks"][0]["strips"] = ["s999999"]
    assert any("existing strip" in line for line in schema.errors(broken, "prepare"))


@pytest.mark.slow
def test_frames_native_crop_and_cli(prepared_base: tuple[Path, Path, dict], capsys: pytest.CaptureFixture[str]) -> None:
    video, work, document = prepared_base
    paths = frame_module.frames(work, 100, 108, roi=(0.0, 0.6, 1.0, 0.2))
    assert paths
    held = 0
    capacity = (1568 // 540) * (1568 // (192 + 36))
    for path in paths:
        image = read_image(path)
        assert max(image.shape[:2]) <= 1568
        held += min(capacity, 8 - held)
    assert held == 8

    first = read_image(paths[0])
    crop = first[36 : 36 + 192, :540]
    source = decode_frame(video, 100)[576:768]
    assert psnr(crop, source) >= 35.0

    native = frame_module.frames(work, 100, 103)
    assert len(native) == 2
    for path in native:
        image = read_image(path)
        assert image.shape[:2] == (
            document["source"]["height"] + 36,
            document["source"]["width"] * 2,
        )
    native_first = read_image(native[0])[36:, :540]
    assert psnr(native_first, decode_frame(video, 100)) >= 35.0

    args = argparse.Namespace(work_dir=str(work), range="100-108", roi="0,0.6,1,0.2", width=None)
    assert frame_module.main(args) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == len(paths)


def test_missing_input_is_one_line(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    args = argparse.Namespace(
        video=str(tmp_path / "missing.mp4"),
        out=str(tmp_path / "out"),
        lang="auto",
        chunk_seconds=8.0,
        frame_width=None,
        no_speech=True,
    )
    assert prepare_module.main(args) == 2
    assert len(capsys.readouterr().err.strip().splitlines()) == 1

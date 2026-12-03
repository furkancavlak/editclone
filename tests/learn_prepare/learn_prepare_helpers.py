from __future__ import annotations

import json
import math
import time
from pathlib import Path

import cv2
import numpy as np

from editmetry.learn import prepare as prepare_module
from tests.card_check.truth_measure import from_truth


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def read_image(path: Path) -> np.ndarray:
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    assert image is not None
    return image


def decode_frame(video: Path, frame_number: int) -> np.ndarray:
    try:
        name = str(video.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        name = str(video)
    capture = cv2.VideoCapture(name)
    assert capture.isOpened()
    capture.set(cv2.CAP_PROP_POS_FRAMES, frame_number)
    ok, frame = capture.read()
    capture.release()
    assert ok
    return frame


def strip_picture(work_dir: Path, document: dict, frame_number: int, *, diff: bool = False) -> np.ndarray:
    layout = document["layout"]
    capacity = layout["cols"] * layout["rows"]
    strip_index, slot = divmod(frame_number, capacity)
    record = document["strips"][strip_index]
    path = work_dir / (record["diff"] if diff else record["image"])
    image = read_image(path)
    row, col = divmod(slot, layout["cols"])
    x = col * layout["tile_w"]
    y = row * (layout["tile_h"] + layout["label_h"]) + layout["label_h"]
    return image[y : y + layout["tile_h"], x : x + layout["tile_w"]]


def psnr(left: np.ndarray, right: np.ndarray) -> float:
    difference = left.astype(np.float64) - right.astype(np.float64)
    mse = float(np.mean(difference * difference))
    return math.inf if mse == 0 else 10.0 * math.log10(255.0 * 255.0 / mse)


def prepare_fixture(video: Path, truth_path: Path, work: Path) -> tuple[Path, float]:
    """Run prepare with the fixture truth as a fast stand-in for the measured bundle."""
    def stand_in_measure(
        source_video: Path,
        out_dir: Path,
        lang: str = "auto",
        speech: bool = True,
    ) -> Path:
        del lang, speech
        measurement = from_truth(truth_path, source_video)
        measurement["words_file"] = None
        output = out_dir / "measure.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(measurement, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return output

    original = prepare_module.measure
    prepare_module.measure = stand_in_measure
    started = time.perf_counter()
    try:
        result = prepare_module.prepare(video, work, speech=False)
    finally:
        prepare_module.measure = original
    return result, time.perf_counter() - started

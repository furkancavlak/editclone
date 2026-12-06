from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
if str(FIXTURES) not in sys.path:
    sys.path.insert(0, str(FIXTURES))

import make_probe  # noqa: E402
from editclone import proc  # noqa: E402
from editclone.measure.bundle import measure  # noqa: E402


SIZE = (540, 960)


def _load_truth(folder: Path) -> dict:
    return json.loads((folder / "probe.truth.json").read_text(encoding="utf-8"))


def _decoded(path: Path, wanted: set[int]) -> dict[int, np.ndarray]:
    capture = cv2.VideoCapture(str(path))
    result: dict[int, np.ndarray] = {}
    index = 0
    try:
        while wanted - result.keys():
            ok, image = capture.read()
            if not ok:
                break
            if index in wanted:
                result[index] = image
            index += 1
    finally:
        capture.release()
    assert result.keys() == wanted
    return result


def _psnr(left: np.ndarray, right: np.ndarray) -> float:
    error = np.mean((left.astype(np.float64) - right.astype(np.float64)) ** 2)
    return float("inf") if error == 0 else 10.0 * float(np.log10(255.0**2 / error))


def _local_outside_count(change: np.ndarray, box: list[float]) -> int:
    width, height = SIZE
    x, y, w, h = box
    x0 = max(0, int(np.floor(x * width)) - 3)
    y0 = max(0, int(np.floor(y * height)) - 3)
    x1 = min(width, int(np.ceil((x + w) * width)) + 3)
    y1 = min(height, int(np.ceil((y + h) * height)) + 3)
    outside = change.copy()
    outside[y0:y1, x0:x1] = False
    return int(outside.sum())


@pytest.mark.slow
def test_build_twice_and_every_oracle_frame_is_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    make_probe.build(first, (96, 160))
    make_probe.build(second, (96, 160))
    assert (first / "probe.truth.json").read_bytes() == (second / "probe.truth.json").read_bytes()
    truth = _load_truth(first)
    for frame_i in range(truth["frames"]):
        assert np.array_equal(make_probe.frame(frame_i, (96, 160)), make_probe.frame(frame_i, (96, 160)))


def test_event_starts_boxes_displacements_and_still_ranges() -> None:
    truth = make_probe._truth(SIZE, 30)
    make_probe._check_truth(truth)
    for event in truth["events"]:
        before = make_probe.frame(event["start_f"] - 1, SIZE)
        after = make_probe.frame(event["start_f"], SIZE)
        changed = np.any(before != after, axis=2)
        assert int(changed.sum()) > 0, event["id"]
        if event["box_norm"] is not None:
            assert _local_outside_count(changed, event["box_norm"]) == 0, event["id"]

        if event["kind"] == "pan":
            gray_before = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY).astype(np.float32)[160:520, 20:300]
            gray_after = cv2.cvtColor(after, cv2.COLOR_BGR2GRAY).astype(np.float32)[160:520, 20:300]
            displacement, _response = cv2.phaseCorrelate(gray_before, gray_after)
            axis = 0 if "x-axis" in event["what"] else 1
            expected = event["magnitude_px"] * SIZE[0] / make_probe.REFERENCE_WIDTH
            assert abs(abs(displacement[axis]) - expected) <= 0.5, event["id"]

        if event["kind"] == "zoom":
            endpoint = make_probe.frame(event["end_f"] - 1, SIZE)
            template = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
            target = cv2.cvtColor(endpoint, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0
            warp = np.eye(2, 3, dtype=np.float32)
            _correlation, warp = cv2.findTransformECC(
                template,
                target,
                warp,
                cv2.MOTION_AFFINE,
                (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-7),
                None,
                3,
            )
            scale = float(np.hypot(warp[0, 0], warp[0, 1]))
            measured = abs(scale - 1.0) * SIZE[0]
            expected = event["magnitude_px"] * SIZE[0] / make_probe.REFERENCE_WIDTH
            assert abs(measured - expected) <= 0.5, event["id"]

    for start, end in truth["still"]:
        for frame_i in range(start + 1, end):
            assert np.array_equal(
                make_probe.frame(frame_i - 1, SIZE),
                make_probe.frame(frame_i, SIZE),
            ), (start, end, frame_i)


@pytest.fixture(scope="module")
def encoded_probe(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    folder = tmp_path_factory.mktemp("encoded-probe")
    video = make_probe.build(folder, SIZE)
    return video, _load_truth(folder)


@pytest.mark.slow
def test_encoded_probe_quality_audio_and_measure(encoded_probe: tuple[Path, dict], tmp_path: Path) -> None:
    video, truth = encoded_probe
    rng = np.random.default_rng(8821)
    sample = set(int(item) for item in rng.choice(truth["frames"], size=20, replace=False))
    one_px_events = [event for event in truth["events"] if event.get("magnitude_px") == 1]
    wanted = sample | {event["start_f"] for event in one_px_events} | {event["start_f"] - 1 for event in one_px_events}
    decoded = _decoded(video, wanted)
    psnr_values = [_psnr(decoded[index], make_probe.frame(index, SIZE)) for index in sample]
    assert min(psnr_values) >= 38.0
    for event in one_px_events:
        difference = np.max(
            np.abs(
                decoded[event["start_f"]].astype(np.int16)
                - decoded[event["start_f"] - 1].astype(np.int16)
            ),
            axis=2,
        )
        assert int(np.count_nonzero(difference > 4)) >= 500, event["id"]

    streams = proc.ffprobe_json(video, entries="stream=codec_type,width,height,nb_frames")
    assert {stream["codec_type"] for stream in streams["streams"]} == {"video", "audio"}
    assert int(next(stream for stream in streams["streams"] if stream["codec_type"] == "video")["nb_frames"]) == truth["frames"]

    measured_path = measure(video, tmp_path / "measure", speech=False)
    measured = json.loads(measured_path.read_text(encoding="utf-8"))
    assert measured["source"]["frames"] == truth["frames"]
    assert measured["source"]["has_audio"] is True


def test_half_width_effective_pixel_sizes() -> None:
    truth = make_probe._truth(SIZE, 30)
    scale_sizes = sorted({event["magnitude_px"] for event in truth["events"] if event["kind"] == "zoom"})
    assert [value * SIZE[0] / make_probe.REFERENCE_WIDTH for value in scale_sizes] == [0.5, 1.0, 2.0, 4.0, 8.0]

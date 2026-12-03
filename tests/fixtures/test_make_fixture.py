from __future__ import annotations

import json
import os
import wave
from pathlib import Path

import cv2
import numpy as np
import pytest

from editmetry import proc

from make_fixture import EXPECTED_DROPS, VARIANTS, build


TEST_SIZE = (540, 960)


def _truth(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _frames(video: Path) -> list[np.ndarray]:
    capture = cv2.VideoCapture(os.fspath(video))
    result: list[np.ndarray] = []
    while True:
        ok, frame = capture.read()
        if not ok:
            break
        result.append(frame)
    capture.release()
    return result


def _frame(video: Path, index: int) -> np.ndarray:
    capture = cv2.VideoCapture(os.fspath(video))
    capture.set(cv2.CAP_PROP_POS_FRAMES, index)
    ok, frame = capture.read()
    capture.release()
    assert ok
    return frame


def _decode_audio(video: Path, destination: Path) -> np.ndarray:
    proc.ffmpeg(["-i", video, "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", destination])
    with wave.open(os.fspath(destination), "rb") as wav:
        assert wav.getframerate() == 48_000
        raw = wav.readframes(wav.getnframes())
    return np.frombuffer(raw, dtype="<i2").reshape(-1, 2).copy()


@pytest.fixture(scope="module")
def base_fixture(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    out = tmp_path_factory.mktemp("fixture-base")
    truth_path = build(out, size=TEST_SIZE)
    return out / "base.mp4", _truth(truth_path)


@pytest.mark.slow
def test_base_container(base_fixture: tuple[Path, dict]):
    video, truth = base_fixture
    result = proc.run(
        [
            proc.tool("ffprobe"),
            "-v",
            "error",
            "-count_frames",
            "-show_entries",
            "stream=codec_type,width,height,r_frame_rate,nb_read_frames:format=duration",
            "-of",
            "json",
            video,
        ],
        timeout=120,
    )
    info = json.loads(result.stdout)
    video_stream = next(stream for stream in info["streams"] if stream["codec_type"] == "video")
    assert int(video_stream["nb_read_frames"]) == truth["frames"] == 600
    assert video_stream["r_frame_rate"] == "30/1"
    assert (video_stream["width"], video_stream["height"]) == TEST_SIZE
    assert any(stream["codec_type"] == "audio" for stream in info["streams"])
    assert float(info["format"]["duration"]) == pytest.approx(20.0, abs=0.05)


@pytest.mark.slow
def test_cuts_are_where_truth_says(base_fixture: tuple[Path, dict]):
    video, truth = base_fixture
    frames = _frames(video)
    assert len(frames) == 600
    # This crop excludes both quiet text fields.
    crop = (slice(int(TEST_SIZE[1] * 0.20), int(TEST_SIZE[1] * 0.58)), slice(0, TEST_SIZE[0]))
    diffs = np.array(
        [
            np.mean(cv2.absdiff(frames[i - 1][crop], frames[i][crop]))
            for i in range(1, len(frames))
        ]
    )
    cuts = {shot["start_f"] for shot in truth["shots"][1:]}
    motion_changes = set(range(76, 88)) | set(range(286, 330))
    detected = {i for i in range(1, 600) if diffs[i - 1] > 12.0}
    assert detected == cuts
    assert max(diffs[i - 1] for i in range(1, 600) if i not in cuts | motion_changes) < 3.0


def _estimated_scale(first: np.ndarray, second: np.ndarray) -> float:
    gray_a = cv2.cvtColor(first, cv2.COLOR_BGR2GRAY)
    gray_b = cv2.cvtColor(second, cv2.COLOR_BGR2GRAY)
    orb = cv2.ORB_create(nfeatures=4000, fastThreshold=8)
    points_a, desc_a = orb.detectAndCompute(gray_a, None)
    points_b, desc_b = orb.detectAndCompute(gray_b, None)
    assert desc_a is not None and desc_b is not None
    matches = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(desc_a, desc_b, k=2)
    good = [pair[0] for pair in matches if len(pair) == 2 and pair[0].distance < 0.72 * pair[1].distance]
    source = np.float32([points_a[item.queryIdx].pt for item in good])
    target = np.float32([points_b[item.trainIdx].pt for item in good])
    matrix, _ = cv2.estimateAffinePartial2D(source, target, method=cv2.RANSAC, ransacReprojThreshold=2.0)
    assert matrix is not None
    return float(np.hypot(matrix[0, 0], matrix[0, 1]))


@pytest.mark.slow
def test_zoom_matches_truth(base_fixture: tuple[Path, dict]):
    video, truth = base_fixture
    assert truth["motion"][0]["scale_to"] == 1.12
    assert _estimated_scale(_frame(video, 75), _frame(video, 110)) == pytest.approx(1.12, abs=0.01)
    assert _estimated_scale(_frame(video, 0), _frame(video, 70)) == pytest.approx(1.0, abs=0.005)


@pytest.mark.slow
def test_sfx_times(tmp_path: Path, base_fixture: tuple[Path, dict]):
    base_video, truth = base_fixture
    no_sfx_truth = build(tmp_path, "no_sfx", TEST_SIZE)
    base_audio = _decode_audio(base_video, tmp_path / "base.wav").astype(np.float32)
    quiet_audio = _decode_audio(no_sfx_truth.with_name("no_sfx.mp4"), tmp_path / "quiet.wav").astype(np.float32)
    residual = base_audio - quiet_audio
    window = 480  # 10 ms

    def energy(samples: np.ndarray, center: int) -> float:
        return float(np.mean(samples[center : center + window] ** 2))

    for hit_s in truth["sfx_s"]:
        expected = int(round(hit_s * 48_000))
        offsets = range(-2_400, 3_841, 48)
        energies = [energy(residual, expected + offset) for offset in offsets]
        peak_offset = list(offsets)[int(np.argmax(energies))]
        assert abs(peak_offset) <= 480
        baseline = energy(residual, expected - 24_000)
        assert energy(residual, expected) > baseline * 20.0 + 1.0


@pytest.mark.slow
def test_caption_box_contains_ink(tmp_path: Path, base_fixture: tuple[Path, dict]):
    video, truth = base_fixture
    no_captions_truth = build(tmp_path, "no_captions", TEST_SIZE)
    caption = next(item for item in truth["text"] if item["kind"] == "caption")
    frame_i = (caption["start_f"] + caption["end_f"] - 1) // 2
    frame = _frame(video, frame_i)
    no_caption = _frame(no_captions_truth.with_name("no_captions.mp4"), frame_i)
    x, y, w, h = caption["box_norm"]
    x0, y0 = int(round(x * TEST_SIZE[0])), int(round(y * TEST_SIZE[1]))
    x1, y1 = int(round((x + w) * TEST_SIZE[0])), int(round((y + h) * TEST_SIZE[1]))
    assert np.any(np.max(frame[y0:y1, x0:x1], axis=2) > 235)
    assert not np.any(np.max(no_caption[y0:y1, x0:x1], axis=2) > 235)
    outer = frame[max(0, y0 - 10) : min(TEST_SIZE[1], y1 + 10), max(0, x0 - 10) : min(TEST_SIZE[0], x1 + 10)]
    inner_mask = np.ones(outer.shape[:2], dtype=bool)
    inner_mask[y0 - max(0, y0 - 10) : y1 - max(0, y0 - 10), x0 - max(0, x0 - 10) : x1 - max(0, x0 - 10)] = False
    assert not np.any(np.max(outer, axis=2)[inner_mask] > 235)


@pytest.mark.slow
def test_deterministic(tmp_path: Path):
    first_truth = build(tmp_path / "first", size=TEST_SIZE)
    second_truth = build(tmp_path / "second", size=TEST_SIZE)
    assert first_truth.read_bytes() == second_truth.read_bytes()
    first_video = first_truth.with_name("base.mp4")
    second_video = second_truth.with_name("base.mp4")
    for frame_i in (0, 100, 300, 599):
        assert np.array_equal(_frame(first_video, frame_i), _frame(second_video, frame_i))
    first_audio = _decode_audio(first_video, tmp_path / "first.wav")
    second_audio = _decode_audio(second_video, tmp_path / "second.wav")
    assert np.array_equal(first_audio, second_audio)


@pytest.mark.slow
def test_variants_expect(tmp_path: Path):
    build(tmp_path, "all", TEST_SIZE)
    for variant in VARIANTS:
        truth = _truth(tmp_path / f"{variant}.truth.json")
        assert truth["expect"]["dropped_metrics"] == EXPECTED_DROPS[variant]
    assert len(_truth(tmp_path / "degraded.truth.json")["shots"]) == 3
    assert all(len(group["words"]) >= 7 for group in _truth(tmp_path / "degraded.truth.json")["caption_groups"])


@pytest.mark.slow
def test_non_ascii_out_dir(tmp_path: Path):
    truth = build(tmp_path / "fikstür çıktı İ", size=TEST_SIZE)
    assert truth.is_file()
    assert truth.with_name("base.mp4").is_file()

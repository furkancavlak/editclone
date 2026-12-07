from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from editclone.apply.plan import TimeMap
from editclone.apply.recipe import ApplyContext
from editclone.apply.speaker_card import SpeakerCardRenderer
from editclone.matte.prepare import prepare_for_apply


class FakeBackend:
    name = "modnet"
    model_sha256 = "a" * 64
    provider = "test-cpu"

    def matte(self, rgb: np.ndarray, timestamp_ms: int) -> np.ndarray:
        del timestamp_ms
        return np.full(rgb.shape[:2], float(rgb[0, 0, 0]) / 255.0, dtype=np.float32)


class FakeReader:
    calls: list[int] = []

    def __init__(self, path: Path, width: int, height: int):
        del path
        self.width, self.height = width, height

    def get(self, n: int) -> np.ndarray:
        self.calls.append(n)
        return np.full((self.height, self.width, 3), n, dtype=np.uint8)

    def close(self) -> None:
        return None


def fake_factory(requested: str, device: str, fallback: str):
    assert (requested, device, fallback) == ("auto", "cpu", "plain_card")
    return FakeBackend(), []


def test_matte_cache_shares_sample_and_hold_frames_and_recovers_partial_entry(tmp_path: Path):
    recording = tmp_path / "recording.bin"
    recording.write_bytes(b"source")
    tm = TimeMap([{"raw_start_s": 0.0, "raw_end_s": 1.0}], 30)
    request = {"backend": "auto", "device": "cpu", "fallback": "plain_card"}
    FakeReader.calls = []
    run = prepare_for_apply(recording, tm, 24.0, 32, 48, request, cache_root=tmp_path / "cache",
                            backend_factory=fake_factory, reader_factory=FakeReader)
    assert run.used == "modnet"
    assert run.document["unique_masks"] == 24
    assert len(run.document["frames"]) == 30
    assert FakeReader.calls == list(range(24))
    assert run.document["frames"][0]["file"] == run.document["frames"][1]["file"]
    assert run.matte_at(29).shape == (48, 32)

    # A public cache is published only after validation. If an old/incomplete entry exists, rebuild it.
    missing = run.folder / run.document["frames"][-1]["file"]
    missing.unlink()
    FakeReader.calls = []
    repaired = prepare_for_apply(recording, tm, 24.0, 32, 48, request, cache_root=tmp_path / "cache",
                                 backend_factory=fake_factory, reader_factory=FakeReader)
    assert missing.is_file() and repaired.document == run.document
    assert FakeReader.calls == list(range(24))


def test_failed_backend_falls_back_for_the_whole_scene(tmp_path: Path):
    recording = tmp_path / "recording.bin"
    recording.write_bytes(b"source")
    tm = TimeMap([{"raw_start_s": 0.0, "raw_end_s": 0.1}], 30)

    def fail(_requested: str, _device: str, _fallback: str):
        raise RuntimeError("broken weights")

    run = prepare_for_apply(recording, tm, 30.0, 16, 16, {"backend": "modnet", "fallback": "plain_card"},
                            cache_root=tmp_path / "cache", backend_factory=fail)
    assert run.used == "plain_card"
    assert run.matte_at(0) is None
    assert "broken weights" in run.log()["reason"]


class CardContext:
    frames = 2

    def __init__(self, matte: np.ndarray | None):
        self.matte = matte

    def matte_at(self, f: int):
        del f
        return self.matte


def test_speaker_card_draws_the_person_outside_only_above_the_card():
    picture = np.zeros((160, 90, 3), dtype=np.uint8)
    picture[:] = [15, 35, 65]
    picture[20:100, 25:65] = [240, 30, 20]
    matte = np.zeros((160, 90), dtype=np.float32)
    matte[20:100, 25:65] = 1.0
    placement = {"at_f": 0, "until_f": 2, "params": {}}
    with_matte = SpeakerCardRenderer(CardContext(matte), placement).frame(0, picture)
    plain = SpeakerCardRenderer(CardContext(None), placement).frame(0, picture)
    card_top = int(round(0.56 * 160))
    renderer = SpeakerCardRenderer(CardContext(matte), placement)
    renderer.frame(0, picture)
    geo = renderer._geometry(90, 160)
    inside = geo["card_alpha"][..., 0] >= 1.0
    assert np.count_nonzero(with_matte[:card_top] != plain[:card_top]) > 0
    assert np.array_equal(with_matte[inside], plain[inside])          # nothing inside the card is painted twice
    corner_rows = card_top + max(4, int(round(0.045 * int(round(0.87 * 90)))))
    assert np.array_equal(with_matte[corner_rows:], plain[corner_rows:])  # below the top corners: plain card


def test_speaker_card_paper_grid_draws_lines_outside_the_card_only():
    import numpy as np
    from types import SimpleNamespace
    from editclone.apply.speaker_card import make_speaker_card

    ctx = SimpleNamespace(frames=10, matte_at=lambda f: None)
    placement = {"at_f": 0, "until_f": 10, "params": {
        "card_norm": [0.1, 0.6, 0.8, 0.4], "background": [236, 235, 231], "accent": [236, 235, 231],
        "grid": {"step_frac": 0.1, "color": [200, 200, 200], "width_frac": 0.01}, "accent_bar": False}}
    renderer = make_speaker_card(ctx, placement)
    picture = np.full((200, 100, 3), 40, dtype=np.uint8)
    out = renderer.frame(0, picture)
    page_rows = out[:100]
    assert (page_rows == 200).all(axis=2).any() and (page_rows == 236).any()   # grid lines and paper above the card
    assert (out[150, 50] == 40).all()                                          # inside the card: the recording
    flat = make_speaker_card(ctx, {"at_f": 0, "params": {"background": [236, 235, 231]}}).frame(0, picture)
    assert not (flat[30:100] == 200).all(axis=2).any()                         # no grid unless asked


def test_speaker_card_zoomed_picture_lets_raised_hands_leave_past_the_side_edges():
    # A 90x160 frame, card x 0.07-0.94 from 0.73 down off the bottom edge; the recording is 1.4x the card width.
    picture = np.zeros((160, 90, 3), dtype=np.uint8)
    picture[:] = [15, 35, 65]
    matte = np.zeros((160, 90), dtype=np.float32)
    picture[30:160, 35:55] = [240, 30, 20]       # head and body
    matte[30:160, 35:55] = 1.0
    picture[60:100, 80:90] = [20, 220, 40]       # raised hand at the right edge of the recording
    matte[60:100, 80:90] = 1.0
    params = {"card_norm": [0.07, 0.73, 0.87, 0.27], "zoom": 1.4, "lift": 0.35, "radius_frac": 0.03,
              "accent_bar": False}
    placement = {"at_f": 0, "until_f": 2, "params": params}
    renderer = SpeakerCardRenderer(CardContext(matte), placement)
    out = renderer.frame(0, picture)
    plain = SpeakerCardRenderer(CardContext(None), placement).frame(0, picture)
    geo = renderer._geometry(90, 160)
    card = geo["card_alpha"][..., 0]
    inside = card >= 1.0
    assert np.array_equal(out[inside], plain[inside])                       # inside the card: painted once
    right_of_card = slice(int(round((0.07 + 0.87) * 90)) + 1, 90)
    hand = (out[:, right_of_card, 1] > 150) & (out[:, right_of_card, 0] < 100)
    assert hand.any()                                                       # the hand is on the paper past the side
    rows_over = np.nonzero(hand.any(axis=1))[0]
    assert rows_over.max() >= int(0.73 * 160)                               # beside the card, not only above it
    assert ((out[:int(0.73 * 160)] != plain[:int(0.73 * 160)]).any())       # head/body still rises over the top
    side_only = SpeakerCardRenderer(CardContext(matte), {"at_f": 0, "params": {**params, "spill": ["top"]}})
    assert not (side_only.frame(0, picture)[int(0.73 * 160) + 8:, right_of_card] != plain[int(0.73 * 160) + 8:,
                                                                                         right_of_card]).any()


def test_speaker_card_running_off_the_bottom_has_no_bottom_corners():
    renderer = SpeakerCardRenderer(CardContext(None), {"at_f": 0, "params": {
        "card_norm": [0.07, 0.73, 0.87, 0.27], "radius_frac": 0.1, "accent_bar": False}})
    picture = np.full((200, 100, 3), 40, dtype=np.uint8)
    out = renderer.frame(0, picture)
    assert (out[199, 7] == 40).all() and (out[199, 93] == 40).all()       # square, card runs off the frame
    assert not (out[146, 7] == 40).all()                                   # the top corners stay rounded

"""Fixture-truth adapters used by plan tests."""
from __future__ import annotations

from copy import deepcopy

# Exact speech truth published by tests/fixtures/make_fixture.py.  Keeping this
# adapter media-free makes the plan suite fast while retaining the same six
# sentence slots and 20-second source duration.
DURATION_S = 20.0
SPEECH_STARTS = (0.50, 3.40, 6.60, 9.80, 13.00, 16.20)
SENTENCES = (
    "We start with one bright and simple idea.",
    "Quick cuts keep each short moment moving forward.",
    "Clear captions help every viewer follow the story.",
    "Small zooms bring fresh energy into each scene.",
    "Sharp sound hits make important changes feel obvious.",
    "A strong ending makes the whole message memorable.",
)


def fixture_documents() -> tuple[dict, list[dict], dict]:
    """Build measure/words/card documents from the fixture's exact speech truth."""
    words: list[dict] = []
    for sentence, sentence_start in zip(SENTENCES, SPEECH_STARTS, strict=True):
        tokens = sentence.split()
        step = 1.6 / len(tokens)
        for token_i, token in enumerate(tokens):
            start = sentence_start + token_i * step
            words.append(
                {
                    "i": len(words),
                    "text": token,
                    "start_s": round(start, 3),
                    "end_s": round(start + step * 0.82, 3),
                    "prob": 1.0,
                }
            )
    source = {
        "path": "C:/synthetic/base.mp4",
        "sha256": "a" * 64,
        "duration_s": DURATION_S,
        "fps": 30.0,
        "width": 540,
        "height": 960,
        "frames": 600,
        "has_audio": True,
    }
    measure = {"source": source, "words_file": "words.json"}
    card = {
        "name": "fast-challenge-v1",
        "pacing": {"speech_gap_p90_s": {"value": 0.3}, "wps": {"value": 3.0}},
        "motion": {
            "zooms_per_10s": {"value": 1.0},
            "zoom_scale": {"value": 1.12},
            "slow_push_share": {"value": 0.0},
        },
        "captions": {
            "present": True,
            "words_per_group": {"value": 2.5},
            "active_word": True,
            "case": "upper",
        },
    }
    return measure, words, card


def cloned() -> tuple[dict, list[dict], dict]:
    return deepcopy(fixture_documents())

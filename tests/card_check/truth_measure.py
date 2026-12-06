"""Fixture-truth adapter used by the card/check acceptance tests."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from statistics import median
from typing import Callable

from editclone import schema


_FALLBACK_SENTENCES = (
    "We start with one bright and simple idea.",
    "Quick cuts keep each short moment moving forward.",
    "Clear captions help every viewer follow the story.",
    "Small zooms bring fresh energy into each scene.",
    "Sharp sound hits make important changes feel obvious.",
    "A strong ending makes the whole message memorable.",
)
_FALLBACK_STARTS = (0.50, 3.40, 6.60, 9.80, 13.00, 16.20)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _speech_segments(truth: dict) -> list[dict]:
    speech = truth.get("speech")
    if isinstance(speech, dict) and speech.get("segments"):
        return list(speech["segments"])
    return [
        {"i": index, "text": text, "start_s": start, "end_s": start + 1.8, "words": text.split()}
        for index, (text, start) in enumerate(zip(_FALLBACK_SENTENCES, _FALLBACK_STARTS, strict=True))
    ]


def _word_timing(segments: list[dict]) -> list[dict]:
    words = []
    for segment in segments:
        tokens = list(segment.get("words") or str(segment["text"]).split())
        start = float(segment["start_s"])
        end = float(segment["end_s"])
        slot = (end - start) / len(tokens)
        for token_index, token in enumerate(tokens):
            word_start = start + token_index * slot
            words.append(
                {
                    "text": token,
                    "start_s": word_start,
                    "end_s": start + (token_index + 1) * slot,
                }
            )
    return words


def from_truth(truth_path: Path, source_path: Path | None = None) -> dict:
    """Convert one fixture truth file into a schema-valid measure dictionary."""
    truth_path = Path(truth_path)
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    video = source_path or truth_path.with_name(truth_path.name.replace(".truth.json", ".mp4"))
    segments = _speech_segments(truth)
    words = _word_timing(segments)
    silences = []
    for previous, current in zip(segments, segments[1:]):
        start = float(previous["end_s"])
        end = float(current["start_s"])
        if end - start >= 0.15:
            silences.append({"start_s": start, "end_s": end})
    spoken_s = sum(float(item["end_s"]) - float(item["start_s"]) for item in segments)
    fps = float(truth["fps"])
    caption_groups = [
        {
            "start_f": item["start_f"],
            "end_f": item["end_f"],
            "n_words": len(item["words"]),
            "conf": 1.0,
        }
        for item in truth["caption_groups"]
    ]
    result = {
        "schema": "editmetry.measure/v1",
        "source": {
            "path": str(video.resolve()),
            "sha256": _sha256(video) if video.is_file() else hashlib.sha256(str(video).encode()).hexdigest(),
            "duration_s": truth["duration_s"],
            "fps": fps,
            "width": truth["width"],
            "height": truth["height"],
            "frames": truth["frames"],
            "has_audio": True,
        },
        "shots": [{**item, "conf": 1.0} for item in truth["shots"]],
        "motion": [{**item, "conf": 1.0} for item in truth["motion"]],
        "text": [{**item, "conf": 1.0} for item in truth["text"]],
        "speech": {
            "language": "en",
            "wps": len(words) / spoken_s,
            "silences": silences,
            "spoken_s": spoken_s,
        },
        "words_file": "words.json",
        "audio": {
            "lufs_i": -14.0,
            "true_peak_db": -1.2,
            "onsets_s": list(truth["sfx_s"]),
            "sfx_candidates": [{"t_s": value, "strength": 0.9} for value in truth["sfx_s"]],
            "music_ratio": 0.4,
        },
        "caption_groups": caption_groups,
        "method": {"fixture": "fixture truth adapter", "words": "evenly spread inside speech segments"},
        "warnings": [{"code": "short_video", "message": "Synthetic fixture is 20 seconds."}],
    }
    schema.check(result, "measure")
    return result


def measure_fn_for(truth_dir: Path, default_variant: str = "base", wps_factor: float = 1.0) -> Callable:
    """Return a stand-in measure function that writes validated measure JSON."""
    truth_dir = Path(truth_dir)
    variants = {"base", "degraded", "no_zoom", "no_captions", "no_sfx"}

    def measure_fn(video: Path, out_dir: Path) -> Path:
        variant = video.stem if video.stem in variants else default_variant
        obj = from_truth(truth_dir / f"{variant}.truth.json", Path(video))
        obj["speech"]["wps"] *= wps_factor
        schema.check(obj, "measure")
        output = Path(out_dir) / "measure.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        return output

    return measure_fn


def median_silence(measure: dict) -> float:
    """Small test helper retained for hand calculations."""
    return median(item["end_s"] - item["start_s"] for item in measure["speech"]["silences"])

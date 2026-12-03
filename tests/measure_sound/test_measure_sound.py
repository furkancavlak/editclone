from __future__ import annotations

import argparse
import json
import re
import shutil
import string
from pathlib import Path

import pytest

from editmetry import proc, schema
from editmetry.measure import audio, bundle, speech
from tests.fixtures.make_fixture import build


SIZE = (540, 960)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fixture_pair(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict, Path]:
    out = tmp_path_factory.mktemp("measure-sound-fixture")
    truth_path = build(out, "base", SIZE)
    no_sfx_truth = build(out, "no_sfx", SIZE)
    return truth_path.with_name("base.mp4"), _read(truth_path), no_sfx_truth.with_name("no_sfx.mp4")


def _ebur128_lufs(video: Path) -> float:
    result = proc.ffmpeg(
        ["-i", video, "-map", "0:a:0", "-filter:a", "ebur128=peak=true", "-f", "null", "NUL"],
        timeout=180,
    )
    values = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s+LUFS", result.stderr)
    assert values
    return float(values[-1])


@pytest.mark.slow
def test_audio_matches_independent_ffmpeg_and_truth(fixture_pair: tuple[Path, dict, Path]):
    video, truth, no_sfx_video = fixture_pair
    measured = audio.analyze(video)
    assert measured is not None
    assert measured["lufs_i"] == pytest.approx(_ebur128_lufs(video), abs=0.3)
    strong = [item for item in measured["sfx_candidates"] if item["strength"] >= 0.5]
    for expected in truth["sfx_s"]:
        assert min(abs(item["t_s"] - expected) for item in strong) <= 0.04

    no_sfx = audio.analyze(no_sfx_video)
    assert no_sfx is not None
    assert not [item for item in no_sfx["sfx_candidates"] if item["strength"] >= 0.5]
    speech_segments = truth["speech"]["segments"]
    for item in strong:
        inside_speech = any(segment["start_s"] <= item["t_s"] <= segment["end_s"] for segment in speech_segments)
        close_to_hit = any(abs(item["t_s"] - hit) <= 0.04 for hit in truth["sfx_s"])
        assert not inside_speech or close_to_hit


def _plain(word: str) -> str:
    return word.casefold().strip(string.punctuation)


@pytest.mark.slow
def test_transcribe_recognition_timing_and_determinism(fixture_pair: tuple[Path, dict, Path]):
    video, truth, _ = fixture_pair
    first = speech.transcribe(video, lang="en")
    second = speech.transcribe(video, lang="en")
    assert first is not None and second == first
    expected_words = [_plain(word) for segment in truth["speech"]["segments"] for word in segment["words"]]
    actual_words = [_plain(word["text"]) for word in first["words"]]
    recognized = sum(1 for word in expected_words if word in actual_words)
    assert recognized / len(expected_words) >= 0.85
    cursor = 0
    for segment in truth["speech"]["segments"]:
        wanted = _plain(segment["words"][0])
        found = next(index for index in range(cursor, len(actual_words)) if actual_words[index] == wanted)
        assert first["words"][found]["start_s"] == pytest.approx(segment["start_s"], abs=0.25)
        cursor = found + 1


def test_speech_stats_exact():
    words = [
        {"i": 0, "start_s": 0.2, "end_s": 0.5},
        {"i": 1, "start_s": 0.6, "end_s": 1.0},
        {"i": 2, "start_s": 1.3, "end_s": 1.5},
    ]
    assert speech.speech_stats(words, 2.0) == {
        "wps": 3.0,
        "silences": [
            {"start_s": 0.0, "end_s": 0.2},
            {"start_s": 1.0, "end_s": 1.3},
            {"start_s": 1.5, "end_s": 2.0},
        ],
        "spoken_s": 1.0,
    }


def _fixture_transcription(truth: dict) -> dict:
    words = []
    for segment in truth["speech"]["segments"]:
        count = len(segment["words"])
        duration = segment["end_s"] - segment["start_s"]
        for word_index, text in enumerate(segment["words"]):
            start = segment["start_s"] + duration * word_index / max(count, 1)
            words.append(
                {
                    "i": len(words),
                    "text": text,
                    "start_s": round(start, 3),
                    "end_s": round(start + max(0.001, duration / count), 3),
                    "prob": 0.99,
                }
            )
    # Only determinism and schema shape matter to this orchestration stand-in.
    for index, word in enumerate(words):
        word["i"] = index
        if index and word["start_s"] < words[index - 1]["end_s"]:
            word["start_s"] = words[index - 1]["end_s"]
        if word["end_s"] <= word["start_s"]:
            word["end_s"] = round(word["start_s"] + 0.001, 3)
    return {
        "language": "en",
        "model": "fixture-stand-in",
        "device": "cpu/int8",
        "words": words,
    }


@pytest.mark.slow
def test_bundle_writes_valid_identical_files(
    tmp_path: Path, fixture_pair: tuple[Path, dict, Path], monkeypatch: pytest.MonkeyPatch
):
    video, truth, _ = fixture_pair
    monkeypatch.setattr(bundle.speech_measure, "transcribe", lambda *_args, **_kwargs: _fixture_transcription(truth))
    out = tmp_path / "bundle"
    measure_path = bundle.measure(video, out, lang="en")
    first_measure = measure_path.read_bytes()
    first_words = (out / "words.json").read_bytes()
    assert not schema.errors(_read(measure_path), "measure")
    assert not schema.errors(_read(out / "words.json"), "words")
    assert _read(measure_path)["source"]["frames"] == 600
    bundle.measure(video, out, lang="en")
    assert measure_path.read_bytes() == first_measure
    assert (out / "words.json").read_bytes() == first_words


def _make_video(path: Path, audio_filter: str | None) -> None:
    args: list[object] = ["-f", "lavfi", "-i", "color=c=black:s=540x960:r=30:d=6"]
    if audio_filter:
        args.extend(["-f", "lavfi", "-i", audio_filter, "-shortest"])
    args.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    if audio_filter:
        args.extend(["-c:a", "aac"])
    args.append(path)
    proc.ffmpeg(args, timeout=180)


@pytest.mark.slow
def test_no_audio_and_silence_succeed(tmp_path: Path):
    no_audio = tmp_path / "no-audio.mp4"
    silence = tmp_path / "silence.mp4"
    _make_video(no_audio, None)
    _make_video(silence, "anullsrc=r=48000:cl=stereo:d=6")

    no_audio_measure = _read(bundle.measure(no_audio, tmp_path / "no-audio-out"))
    assert no_audio_measure["speech"] is None and no_audio_measure["audio"] is None
    assert {item["code"] for item in no_audio_measure["warnings"]} >= {"no_audio", "no_speech"}

    silence_measure = _read(bundle.measure(silence, tmp_path / "silence-out"))
    assert silence_measure["speech"] is None
    assert silence_measure["audio"] is not None
    assert "no_speech" in {item["code"] for item in silence_measure["warnings"]}


@pytest.mark.slow
def test_spaces_and_turkish_letters_work(
    tmp_path: Path, fixture_pair: tuple[Path, dict, Path], monkeypatch: pytest.MonkeyPatch
):
    video, truth, _ = fixture_pair
    folder = tmp_path / "Türkçe ölçüm alanı"
    folder.mkdir()
    copied = folder / "girdi çekim.mp4"
    shutil.copyfile(video, copied)
    monkeypatch.setattr(bundle.speech_measure, "transcribe", lambda *_args, **_kwargs: _fixture_transcription(truth))
    output = folder / "çıktı ölçüm"
    result = bundle.measure(copied, output, lang="en")
    assert result.is_file() and (output / "words.json").is_file()


def test_main_missing_input_is_bilingual(capsys: pytest.CaptureFixture[str], tmp_path: Path):
    args = argparse.Namespace(video=str(tmp_path / "missing.mp4"), out=str(tmp_path), lang="auto", no_speech=False)
    assert bundle.main(args) == 2
    error = capsys.readouterr().err
    assert "input file not found" in error and "girdi dosyası bulunamadı" in error

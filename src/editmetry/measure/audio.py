"""Deterministic loudness, onset and short broadband hit measurement."""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import wave
from pathlib import Path

import librosa
import numpy as np

from editmetry import proc


SAMPLE_RATE = 22_050
HOP_LENGTH = 128


def _has_audio(video: Path) -> bool:
    info = proc.ffprobe_json(video, entries="stream=codec_type")
    return any(stream.get("codec_type") == "audio" for stream in info.get("streams", []))


def _loudness(video: Path) -> tuple[float, float]:
    result = proc.ffmpeg(
        [
            "-loglevel",
            "info",
            "-i",
            video,
            "-map",
            "0:a:0",
            "-af",
            "loudnorm=I=-14:TP=-1:LRA=11:print_format=json",
            "-f",
            "null",
            os.devnull,
        ],
        timeout=300,
    )
    matches = re.findall(r"\{\s*\"input_i\".*?\}", result.stderr, flags=re.DOTALL)
    if not matches:
        raise ValueError("ffmpeg loudnorm did not return a measurement")
    measured = json.loads(matches[-1])

    def finite_or_floor(value: object) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return -120.0
        return round(number if math.isfinite(number) else -120.0, 3)

    return finite_or_floor(measured.get("input_i")), finite_or_floor(measured.get("input_tp"))


def _extract_audio(video: Path) -> np.ndarray:
    with tempfile.TemporaryDirectory(prefix="editmetry-audio-") as temp:
        wav_path = Path(temp) / "audio.wav"
        proc.ffmpeg(
            [
                "-loglevel",
                "error",
                "-i",
                video,
                "-map",
                "0:a:0",
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(SAMPLE_RATE),
                "-c:a",
                "pcm_s16le",
                wav_path,
            ],
            timeout=300,
        )
        with wave.open(os.fspath(wav_path), "rb") as handle:
            raw = handle.readframes(handle.getnframes())
        return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def _short_broadband_hits(samples: np.ndarray, onset_envelope: np.ndarray) -> list[dict]:
    if samples.size < 1024 or not np.any(onset_envelope > 0):
        return []
    stft = np.abs(librosa.stft(samples, n_fft=1024, hop_length=HOP_LENGTH, center=False))
    flatness = librosa.feature.spectral_flatness(S=stft + 1e-10)[0]
    frequencies = librosa.fft_frequencies(sr=SAMPLE_RATE, n_fft=1024)
    high_band_rms = np.sqrt(np.mean(stft[frequencies > 6000.0] ** 2, axis=0))
    length = min(len(onset_envelope), len(flatness), len(high_band_rms))
    onset = onset_envelope[:length]
    if not length:
        return []
    # Flatness alone hides a noise hit underneath speech; multiplying it by
    # high-band energy keeps the broadband part observable in that case.
    broadband_score = flatness[:length] * high_band_rms[:length]
    threshold = max(0.025, float(np.median(broadband_score)) * 12.0)
    active = np.flatnonzero(broadband_score >= threshold)
    groups: list[np.ndarray] = []
    if active.size:
        splits = np.flatnonzero(np.diff(active) > 1) + 1
        groups = list(np.split(active, splits))
    candidates: list[dict] = []
    for group in groups:
        if group.size * HOP_LENGTH / SAMPLE_RATE > 0.15:
            continue
        frame = int(group[int(np.argmax(broadband_score[group]))])
        score = float(broadband_score[frame])
        strength = min(1.0, 0.45 + score / 0.2)
        # With center=False the spectral window starts at the frame time; its
        # centre gives the physical transient time to within one hop.
        time_s = (frame * HOP_LENGTH + 512) / SAMPLE_RATE
        candidates.append(
            {
                "t_s": round(float(time_s), 3),
                "strength": round(strength, 3),
            }
        )
    return candidates


def analyze(video: Path) -> dict | None:
    """Measure audio, returning ``None`` only when the file has no audio stream."""
    video = Path(video)
    if not video.is_file():
        raise ValueError(f"audio input does not exist: {video}")
    if not _has_audio(video):
        return None
    lufs_i, true_peak_db = _loudness(video)
    samples = _extract_audio(video)
    if samples.size == 0 or float(np.max(np.abs(samples))) < 1e-6:
        return {
            "lufs_i": lufs_i,
            "true_peak_db": true_peak_db,
            "onsets_s": [],
            "sfx_candidates": [],
            "music_ratio": 0.0,
        }
    onset_envelope = librosa.onset.onset_strength(y=samples, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    onset_frames = librosa.onset.onset_detect(
        onset_envelope=onset_envelope,
        sr=SAMPLE_RATE,
        hop_length=HOP_LENGTH,
        units="frames",
        backtrack=False,
    )
    onsets = [
        round(float(value), 3)
        for value in librosa.frames_to_time(onset_frames, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    ]
    return {
        "lufs_i": lufs_i,
        "true_peak_db": true_peak_db,
        "onsets_s": onsets,
        "sfx_candidates": _short_broadband_hits(samples, onset_envelope),
        "music_ratio": 0.0,
    }

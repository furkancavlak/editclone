"""Deterministic word timing with the locally installed faster-whisper model."""
from __future__ import annotations

import os
import re
import shutil
import site
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np

from editmetry import proc


MODEL_ID = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
SAMPLE_RATE = 16_000
_DLL_HANDLES: list[Any] = []
_DLL_SCAN_RESULT: dict[str, list[str]] | None = None


def _has_audio(video: Path) -> bool:
    info = proc.ffprobe_json(video, entries="stream=codec_type")
    return any(stream.get("codec_type") == "audio" for stream in info.get("streams", []))


def _site_package_roots() -> list[Path]:
    """Find site-packages roots for the current and py-launcher interpreters."""
    candidates: set[Path] = set()
    for value in [*sys.path, *site.getsitepackages(), site.getusersitepackages()]:
        if value and Path(value).name.lower() in {"site-packages", "dist-packages"}:
            candidates.add(Path(value))

    launcher = shutil.which("py")
    if launcher:
        result = proc.run([launcher, "-0p"], timeout=10, check=False)
        for line in result.stdout.splitlines():
            match = re.search(r"([A-Za-z]:[/\\].*?\.exe)\s*$", line.strip())
            if not match:
                continue
            executable = Path(match.group(1))
            root = executable.parent.parent if executable.parent.name.lower() == "scripts" else executable.parent
            candidates.add(root / "Lib" / "site-packages")
    return sorted((path for path in candidates if path.is_dir()), key=lambda item: os.fspath(item).casefold())


def _add_cuda_dll_directories() -> dict[str, list[str]]:
    """Add already-installed CUDA library folders; never download or copy DLLs."""
    global _DLL_SCAN_RESULT
    if _DLL_SCAN_RESULT is not None:
        return _DLL_SCAN_RESULT
    found: dict[str, list[str]] = {"cublas64_12.dll": [], "cudnn64_9.dll": []}
    directories: set[Path] = set()
    for root in _site_package_roots():
        for name in found:
            for dll in root.rglob(name):
                resolved = dll.resolve()
                found[name].append(os.fspath(resolved))
                directories.add(resolved.parent)

    ordered = sorted(directories, key=lambda item: os.fspath(item).casefold())
    if ordered:
        current = os.environ.get("PATH", "")
        prefix = os.pathsep.join(os.fspath(path) for path in ordered)
        os.environ["PATH"] = prefix + (os.pathsep + current if current else "")
        if hasattr(os, "add_dll_directory"):
            for path in ordered:
                _DLL_HANDLES.append(os.add_dll_directory(path))
    for name in found:
        found[name] = sorted(set(found[name]), key=str.casefold)
    _DLL_SCAN_RESULT = found
    return _DLL_SCAN_RESULT


def _read_pcm16_mono(path: Path) -> np.ndarray:
    with wave.open(os.fspath(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2 or handle.getframerate() != SAMPLE_RATE:
            raise ValueError("ffmpeg returned an unexpected speech WAV format")
        raw = handle.readframes(handle.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def _extract_audio(video: Path) -> np.ndarray:
    with tempfile.TemporaryDirectory(prefix="editmetry-speech-") as temp:
        wav_path = Path(temp) / "audio-16k.wav"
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
        return _read_pcm16_mono(wav_path)


def _repair_words(raw_words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    repaired: list[dict[str, Any]] = []
    previous_end_ms = 0
    for raw in raw_words:
        text = str(raw.get("text", "")).strip()
        if not text:
            continue
        start_ms = max(previous_end_ms, int(round(max(0.0, float(raw.get("start", 0.0))) * 1000)))
        end_ms = max(start_ms + 1, int(round(max(0.0, float(raw.get("end", 0.0))) * 1000)))
        probability = min(1.0, max(0.0, float(raw.get("probability", 0.0) or 0.0)))
        repaired.append(
            {
                "i": len(repaired),
                "text": text,
                "start_s": start_ms / 1000.0,
                "end_s": end_ms / 1000.0,
                "prob": round(probability, 6),
            }
        )
        previous_end_ms = end_ms
    return repaired


def _align_cluster_starts(raw_words: list[dict[str, Any]], audio: np.ndarray) -> None:
    """Clamp sentence starts to sustained waveform activity, not Whisper pre-roll."""
    if not raw_words or audio.size < SAMPLE_RATE // 10:
        return
    window = SAMPLE_RATE // 100  # 10 ms
    usable = audio[: audio.size - audio.size % window]
    rms = np.sqrt(np.mean(usable.reshape(-1, window) ** 2, axis=1))
    threshold = max(0.003, float(np.percentile(rms, 95)) * 0.08)
    active = rms >= threshold
    sustained = np.convolve(active.astype(np.int8), np.ones(10, dtype=np.int8), mode="valid") >= 7
    cluster_starts = [0]
    for index in range(1, len(raw_words)):
        gap = float(raw_words[index].get("start", 0.0)) - float(raw_words[index - 1].get("end", 0.0))
        if gap >= 0.25:
            cluster_starts.append(index)
    for index in cluster_starts:
        raw_start = float(raw_words[index].get("start", 0.0))
        next_start = float(raw_words[min(index + 1, len(raw_words) - 1)].get("start", raw_start + 0.8))
        first_frame = max(0, int((raw_start - 0.3) * 100))
        last_frame = min(len(sustained), int((next_start + 0.3) * 100))
        matches = np.flatnonzero(sustained[first_frame:last_frame])
        if matches.size:
            raw_words[index]["start"] = (first_frame + int(matches[0])) / 100.0


def _missing_model(error: BaseException) -> bool:
    message = str(error).casefold()
    return any(token in message for token in ("local_files_only", "not found in the cache", "model.bin", "snapshot"))


def _run_whisper(audio: np.ndarray, language: str | None, device: str, compute_type: str) -> tuple[str, list[dict[str, Any]]]:
    from faster_whisper import WhisperModel

    model = WhisperModel(
        MODEL_ID,
        device=device,
        compute_type=compute_type,
        local_files_only=True,
    )
    segments, info = model.transcribe(
        audio,
        language=language,
        word_timestamps=True,
        vad_filter=True,
        temperature=0,
        beam_size=5,
        condition_on_previous_text=False,
    )
    raw_words: list[dict[str, Any]] = []
    for segment in segments:
        for word in segment.words or ():
            raw_words.append(
                {
                    "text": word.word,
                    "start": word.start,
                    "end": word.end,
                    "probability": word.probability,
                }
            )
    detected = str(getattr(info, "language", None) or language or "unknown")
    return detected, raw_words


def transcribe(video: Path, lang: str = "auto") -> dict | None:
    """Return word timestamps, or ``None`` when the file has no usable speech."""
    video = Path(video)
    if not video.is_file():
        raise ValueError(f"speech input does not exist: {video}")
    if not _has_audio(video):
        return None
    audio = _extract_audio(video)
    if audio.size == 0 or float(np.max(np.abs(audio))) < 1e-5:
        return None

    language = None if lang == "auto" else lang
    dlls = _add_cuda_dll_directories()
    cuda_can_load = os.name != "nt" or bool(dlls["cublas64_12.dll"])
    cuda_error: Exception | None = None
    if cuda_can_load:
        try:
            detected, raw_words = _run_whisper(audio, language, "cuda", "float16")
            device = "cuda/float16"
        except Exception as error:
            cuda_error = error
            if _missing_model(error):
                raise ValueError(
                    f"Speech model '{MODEL_ID}' is not available locally; it must be downloaded by the user."
                ) from error
    if not cuda_can_load or cuda_error is not None:
        try:
            detected, raw_words = _run_whisper(audio, language, "cpu", "int8")
            device = "cpu/int8"
        except Exception as cpu_error:
            if _missing_model(cpu_error):
                raise ValueError(
                    f"Speech model '{MODEL_ID}' is not available locally; it must be downloaded by the user."
                ) from cpu_error
            suffix = f" after CUDA failed: {cuda_error}" if cuda_error else ""
            raise RuntimeError(f"speech transcription failed on CPU{suffix}: {cpu_error}") from cpu_error

    _align_cluster_starts(raw_words, audio)
    words = _repair_words(raw_words)
    mean_probability = sum(word["prob"] for word in words) / len(words) if words else 0.0
    if len(words) < 3 or mean_probability < 0.35:
        return None
    return {
        "language": detected,
        "model": MODEL_ID,
        "device": device,
        "words": words,
    }


def speech_stats(words: list[dict], duration_s: float) -> dict:
    """Calculate speech rate and gaps of at least 150 ms."""
    duration = max(0.0, float(duration_s))
    ordered = sorted(words, key=lambda word: (float(word["start_s"]), int(word.get("i", 0))))
    silences: list[dict[str, float]] = []
    cursor = 0.0
    for word in ordered:
        start = min(duration, max(0.0, float(word["start_s"])))
        end = min(duration, max(start, float(word["end_s"])))
        if start - cursor >= 0.15 - 1e-9:
            silences.append({"start_s": round(cursor, 3), "end_s": round(start, 3)})
        cursor = max(cursor, end)
    if duration - cursor >= 0.15 - 1e-9:
        silences.append({"start_s": round(cursor, 3), "end_s": round(duration, 3)})
    silence_s = sum(item["end_s"] - item["start_s"] for item in silences)
    spoken_s = round(max(0.0, duration - silence_s), 3)
    wps = round(len(ordered) / spoken_s, 3) if spoken_s else 0.0
    return {"wps": wps, "silences": silences, "spoken_s": spoken_s}

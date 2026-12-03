"""Generate deterministic synthetic videos with exact editing ground truth."""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import cv2
import numpy as np


# Allow ``python tests/fixtures/make_fixture.py`` from the repository root.
_SRC = Path(__file__).resolve().parents[2] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from editmetry import cache, proc  # noqa: E402


FPS = 30
FRAMES = 600
DURATION_S = 20.0
SAMPLE_RATE = 48_000
GENERATOR_VERSION = "fixture-v1.1.0"
BASE_SHOT_STARTS = (0, 75, 138, 210, 285, 330, 420, 510)
DEGRADED_SHOT_STARTS = (0, 210, 420)
SPEECH_STARTS = (0.50, 3.40, 6.60, 9.80, 13.00, 16.20)
SENTENCES = (
    "We start with one bright and simple idea.",
    "Quick cuts keep each short moment moving forward.",
    "Clear captions help every viewer follow the story.",
    "Small zooms bring fresh energy into each scene.",
    "Sharp sound hits make important changes feel obvious.",
    "A strong ending makes the whole message memorable.",
)
SFX_S = (4.6, 9.5, 14.0)
VARIANTS = ("base", "degraded", "no_zoom", "no_captions", "no_sfx")
EXPECTED_DROPS = {
    "base": [],
    "no_zoom": ["zooms_per_10s", "zoom_scale_median"],
    "no_captions": ["caption_words_per_group", "caption_coverage"],
    "no_sfx": ["sfx_per_10s"],
    "degraded": [
        "cuts_per_10s",
        "shot_len_median",
        "zooms_per_10s",
        "zoom_scale_median",
        "caption_words_per_group",
        "sfx_per_10s",
    ],
}


@dataclass(frozen=True)
class SpeechSegment:
    i: int
    text: str
    start_s: float
    samples: np.ndarray

    @property
    def end_s(self) -> float:
        return self.start_s + len(self.samples) / SAMPLE_RATE


@dataclass(frozen=True)
class TextDraw:
    start_f: int
    end_f: int
    text: str
    kind: str
    origin: tuple[int, int]
    font_scale: float
    thickness: int
    box: tuple[int, int, int, int]
    segment: int | None = None
    words: tuple[str, ...] = ()


def _generator_key(variant: str, size: tuple[int, int]) -> str:
    return cache.key(GENERATOR_VERSION, variant, size, SENTENCES, SPEECH_STARTS)


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(os.fspath(path), "rb") as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        raw = wav.readframes(wav.getnframes())
    if width != 2:
        raise ValueError(f"expected 16-bit speech WAV, got {width * 8}-bit")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, rate


def _resample(samples: np.ndarray, source_rate: int) -> np.ndarray:
    if source_rate == SAMPLE_RATE or len(samples) == 0:
        return samples.astype(np.float32, copy=True)
    count = int(round(len(samples) * SAMPLE_RATE / source_rate))
    source_x = np.arange(len(samples), dtype=np.float64)
    target_x = np.arange(count, dtype=np.float64) * source_rate / SAMPLE_RATE
    return np.interp(target_x, source_x, samples).astype(np.float32)


def _trim_silence(samples: np.ndarray) -> np.ndarray:
    """Trim SAPI's leading/trailing silence at a deterministic amplitude floor."""
    active = np.flatnonzero(np.abs(samples) >= 0.001)
    if not len(active):
        return np.empty(0, dtype=np.float32)
    return samples[active[0] : active[-1] + 1].copy()


def _synthesize_speech(temp_dir: Path) -> tuple[str | None, list[SpeechSegment]]:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        return None, []
    script = (
        "$ErrorActionPreference = 'Stop'; "
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.Rate = 2; "
        "$voice = $s.Voice.Name; "
        "$waves = @(); "
        "$texts = ConvertFrom-Json $env:EDITMETRY_FIXTURE_TEXTS; "
        "foreach ($text in $texts) { "
        "$stream = New-Object System.IO.MemoryStream; "
        "$s.SetOutputToWaveStream($stream); $s.Speak($text); $s.SetOutputToNull(); "
        "$waves += [Convert]::ToBase64String($stream.ToArray()); $stream.Dispose() }; "
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$result = [PSCustomObject]@{voice=$voice; waves=$waves}; "
        "[Console]::Out.WriteLine(($result | ConvertTo-Json -Compress)); $s.Dispose()"
    )
    segments: list[SpeechSegment] = []
    try:
        env = os.environ.copy()
        env["EDITMETRY_FIXTURE_TEXTS"] = json.dumps(SENTENCES, ensure_ascii=False)
        result = proc.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=90,
            env=env,
        )
        payload = json.loads(result.stdout)
        voice = payload.get("voice")
        waves = payload.get("waves")
        if not isinstance(voice, str) or not voice.strip():
            raise ValueError("the default speech voice did not report a name")
        if not isinstance(waves, list) or len(waves) != len(SENTENCES):
            raise ValueError("speech synthesis did not return every WAV payload")
        for i, (text, start_s, encoded_wav) in enumerate(
            zip(SENTENCES, SPEECH_STARTS, waves, strict=True)
        ):
            wav_path = temp_dir / f"speech-{i}.wav"
            if not isinstance(encoded_wav, str):
                raise ValueError("speech synthesis returned an invalid WAV payload")
            wav_path.write_bytes(base64.b64decode(encoded_wav, validate=True))
            raw, rate = _read_wav(wav_path)
            samples = _trim_silence(_resample(raw, rate))
            if not len(samples):
                raise ValueError("speech synthesis produced silence")
            next_limit = SPEECH_STARTS[i + 1] - 0.35 if i + 1 < len(SPEECH_STARTS) else DURATION_S - 0.35
            if start_s + len(samples) / SAMPLE_RATE > next_limit:
                raise ValueError(f"speech segment {i} does not fit its slot")
            segments.append(SpeechSegment(i, text, start_s, samples))
    except (OSError, ValueError, proc.ProcError, wave.Error):
        return None, []
    return voice.strip(), segments


def _mix_audio(segments: Iterable[SpeechSegment], include_sfx: bool) -> np.ndarray:
    mix = np.zeros((int(DURATION_S * SAMPLE_RATE), 2), dtype=np.float32)
    for segment in segments:
        speech = segment.samples
        rms = float(np.sqrt(np.mean(speech * speech)))
        if rms:
            speech = np.clip(speech * (0.18 / rms), -0.72, 0.72)
        start = int(round(segment.start_s * SAMPLE_RATE))
        end = start + len(speech)
        mix[start:end, 0] += speech
        mix[start:end, 1] += speech
    if include_sfx:
        length = int(round(0.070 * SAMPLE_RATE))
        t = np.arange(length, dtype=np.float32) / SAMPLE_RATE
        envelope = np.exp(-t / 0.012).astype(np.float32)
        for i, hit_s in enumerate(SFX_S):
            noise = np.random.default_rng(9100 + i).standard_normal(length).astype(np.float32)
            hit = noise * envelope
            hit *= 0.50 / float(np.max(np.abs(hit)))
            start = int(round(hit_s * SAMPLE_RATE))
            mix[start : start + length, 0] += hit
            mix[start : start + length, 1] += hit
    return np.clip(mix, -0.78, 0.78)


def _write_wav(path: Path, samples: np.ndarray) -> None:
    pcm = np.rint(np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(os.fspath(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm.tobytes())


def _background(width: int, height: int, source_shot: int) -> np.ndarray:
    rng = np.random.default_rng(12000 + source_shot)
    palette = np.array(
        [
            (35, 70, 185),
            (170, 60, 35),
            (45, 155, 70),
            (155, 45, 145),
            (35, 145, 175),
            (160, 105, 35),
            (105, 45, 170),
            (50, 155, 150),
        ],
        dtype=np.float32,
    )
    base = palette[source_shot % len(palette)]
    x = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :, None]
    y = np.linspace(-1.0, 1.0, height, dtype=np.float32)[:, None, None]
    slope_x = rng.uniform(-28.0, 28.0, size=(1, 1, 3)).astype(np.float32)
    slope_y = rng.uniform(-28.0, 28.0, size=(1, 1, 3)).astype(np.float32)
    image = np.broadcast_to(base, (height, width, 3)).copy()
    image += x * slope_x + y * slope_y
    image = np.clip(image, 0, 255).astype(np.uint8)
    shape_count = int(rng.integers(40, 81))
    min_dim = min(width, height)
    for _ in range(shape_count):
        color = tuple(int(v) for v in rng.integers(20, 236, size=3))
        center = (int(rng.integers(0, width)), int(rng.integers(0, height)))
        if rng.random() < 0.52:
            radius = int(rng.integers(max(3, min_dim // 80), max(4, min_dim // 9)))
            cv2.circle(image, center, radius, color, -1, cv2.LINE_AA)
        else:
            rw = int(rng.integers(max(4, width // 40), max(5, width // 6)))
            rh = int(rng.integers(max(4, height // 70), max(5, height // 9)))
            angle = float(rng.integers(0, 180))
            cv2.ellipse(image, center, (rw, rh), angle, 0, 360, color, -1, cv2.LINE_AA)
    noise = rng.integers(-5, 6, size=(height, width, 1), dtype=np.int16)
    image = np.clip(image.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    # Quiet fields make caption/title ink objectively testable without a text detector.
    cv2.rectangle(image, (0, int(height * 0.60)), (width, int(height * 0.84)), (20, 20, 20), -1)
    cv2.rectangle(image, (0, int(height * 0.055)), (width, int(height * 0.18)), (20, 20, 20), -1)
    return image


def _fit_text(
    text: str,
    width: int,
    height: int,
    allowed: tuple[float, float, float, float],
    preferred_scale: float,
) -> tuple[tuple[int, int], float, int, tuple[int, int, int, int]]:
    font = cv2.FONT_HERSHEY_SIMPLEX
    x0, y0, aw, ah = allowed
    max_w = max(1, int(round(aw * width)))
    max_h = max(1, int(round(ah * height)))
    thickness = max(1, int(round(min(width / 540.0, height / 960.0) * 2)))
    outline = thickness + max(1, thickness)
    scale = preferred_scale * min(width / 540.0, height / 960.0)
    while scale > 0.1:
        (text_w, text_h), baseline = cv2.getTextSize(text, font, scale, outline)
        if text_w <= max_w and text_h + baseline <= max_h:
            break
        scale *= 0.95
    center_x = int(round((x0 + aw / 2.0) * width))
    center_y = int(round((y0 + ah / 2.0) * height))
    origin = (center_x - text_w // 2, center_y + (text_h - baseline) // 2)
    mask = np.zeros((height, width), dtype=np.uint8)
    cv2.putText(mask, text, origin, font, scale, 255, outline, cv2.LINE_AA)
    ys, xs = np.nonzero(mask)
    box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    return origin, scale, thickness, box


def _split_words(words: list[str]) -> list[list[str]]:
    groups: list[list[str]] = []
    cursor = 0
    while len(words) - cursor > 3:
        groups.append(words[cursor : cursor + 2])
        cursor += 2
    groups.append(words[cursor:])
    return groups


def _text_draws(
    width: int,
    height: int,
    segments: list[SpeechSegment],
    variant: str,
) -> list[TextDraw]:
    if variant == "no_captions":
        return []
    draws: list[TextDraw] = []
    origin, scale, thickness, box = _fit_text(
        "FIXTURE TITLE", width, height, (0.10, 0.08, 0.80, 0.08), 1.15
    )
    draws.append(TextDraw(15, 60, "FIXTURE TITLE", "title", origin, scale, thickness, box))
    for segment in segments:
        words = segment.text.split()
        groups = [words] if variant == "degraded" else _split_words(words)
        start_f = int(round(segment.start_s * FPS))
        end_f = int(round(segment.end_s * FPS))
        boundaries = [int(round(start_f + (end_f - start_f) * i / len(groups))) for i in range(len(groups) + 1)]
        for group_i, group in enumerate(groups):
            text = " ".join(group)
            origin, scale, thickness, box = _fit_text(
                text,
                width,
                height,
                (0.10, 0.68, 0.80, 0.10),
                0.92 if variant != "degraded" else 0.68,
            )
            draws.append(
                TextDraw(
                    boundaries[group_i],
                    boundaries[group_i + 1],
                    text,
                    "caption",
                    origin,
                    scale,
                    thickness,
                    box,
                    segment.i,
                    tuple(group),
                )
            )
    return draws


def _draw_text(frame: np.ndarray, draw: TextDraw) -> None:
    font = cv2.FONT_HERSHEY_SIMPLEX
    cv2.putText(
        frame,
        draw.text,
        draw.origin,
        font,
        draw.font_scale,
        (0, 0, 0),
        draw.thickness + max(1, draw.thickness),
        cv2.LINE_AA,
    )
    cv2.putText(
        frame,
        draw.text,
        draw.origin,
        font,
        draw.font_scale,
        (255, 255, 255),
        draw.thickness,
        cv2.LINE_AA,
    )


def _scale_for_frame(variant: str, shot: int, frame_i: int) -> float:
    if variant in {"no_zoom", "degraded"}:
        return 1.0
    if shot == 1:
        return 1.0 + 0.12 * min(max((frame_i - 75) / 12.0, 0.0), 1.0)
    if shot == 4:
        return 1.0 + 0.06 * min(max((frame_i - 285) / 44.0, 0.0), 1.0)
    return 1.0


def _render_video(
    path: Path,
    variant: str,
    width: int,
    height: int,
    draws: list[TextDraw],
) -> None:
    starts = DEGRADED_SHOT_STARTS if variant == "degraded" else BASE_SHOT_STARTS
    ends = (*starts[1:], FRAMES)
    source_shots = (0, 3, 6) if variant == "degraded" else tuple(range(len(starts)))
    command = [
        proc.tool("ffmpeg"),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s:v",
        f"{width}x{height}",
        "-r",
        str(FPS),
        "-i",
        "pipe:0",
        "-an",
        "-frames:v",
        str(FRAMES),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-g",
        "30",
        "-keyint_min",
        "30",
        "-sc_threshold",
        "0",
        "-pix_fmt",
        "yuv420p",
        path,
    ]
    process = proc.popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdin is not None
    assert process.stderr is not None
    try:
        for shot, (start, end, source_shot) in enumerate(zip(starts, ends, source_shots, strict=True)):
            background = _background(width, height, source_shot)
            center = ((width - 1) / 2.0, (height - 1) / 2.0)
            for frame_i in range(start, end):
                scale = _scale_for_frame(variant, shot, frame_i)
                if scale == 1.0:
                    frame = background.copy() if any(d.start_f <= frame_i < d.end_f for d in draws) else background
                else:
                    matrix = cv2.getRotationMatrix2D(center, 0.0, scale)
                    frame = cv2.warpAffine(
                        background,
                        matrix,
                        (width, height),
                        flags=cv2.INTER_CUBIC,
                        borderMode=cv2.BORDER_REFLECT_101,
                    )
                active = [draw for draw in draws if draw.start_f <= frame_i < draw.end_f]
                if active:
                    if frame is background:
                        frame = background.copy()
                    for draw in active:
                        _draw_text(frame, draw)
                process.stdin.write(memoryview(np.ascontiguousarray(frame)).cast("B"))
        process.stdin.close()
        stderr = process.stderr.read().decode("utf-8", "replace")
        returncode = process.wait(timeout=180)
    except (BrokenPipeError, OSError) as exc:
        try:
            process.stdin.close()
        except OSError:
            pass
        stderr = process.stderr.read().decode("utf-8", "replace")
        process.wait()
        raise proc.ProcError(command, process.returncode, " | ".join(stderr.strip().splitlines()[-6:])) from exc
    if returncode:
        raise proc.ProcError(command, returncode, " | ".join(stderr.strip().splitlines()[-6:]))


def _norm_box(box: tuple[int, int, int, int], width: int, height: int) -> list[float]:
    x0, y0, x1, y1 = box
    return [x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height]


def _truth(
    variant: str,
    size: tuple[int, int],
    generator_key: str,
    voice: str | None,
    segments: list[SpeechSegment],
    draws: list[TextDraw],
) -> dict[str, Any]:
    width, height = size
    starts = DEGRADED_SHOT_STARTS if variant == "degraded" else BASE_SHOT_STARTS
    ends = (*starts[1:], FRAMES)
    motion: list[dict[str, Any]] = []
    if variant not in {"no_zoom", "degraded"}:
        motion = [
            {
                "shot": 1,
                "kind": "punch_in",
                "scale_from": 1.0,
                "scale_to": 1.12,
                "start_f": 75,
                "end_f": 87,
            },
            {
                "shot": 4,
                "kind": "slow_push",
                "scale_from": 1.0,
                "scale_to": 1.06,
                "start_f": 285,
                "end_f": 329,
            },
        ]
    speech = None
    if voice is not None:
        speech = {
            "voice": voice,
            "segments": [
                {
                    "i": segment.i,
                    "text": segment.text,
                    "start_s": segment.start_s,
                    "end_s": segment.end_s,
                    "words": segment.text.split(),
                }
                for segment in segments
            ],
        }
    text_entries = [
        {
            "start_f": draw.start_f,
            "end_f": draw.end_f,
            "box_norm": _norm_box(draw.box, width, height),
            "kind": draw.kind,
            "text": draw.text,
        }
        for draw in draws
    ]
    caption_groups = [
        {
            "segment": draw.segment,
            "start_f": draw.start_f,
            "end_f": draw.end_f,
            "words": list(draw.words),
        }
        for draw in draws
        if draw.kind == "caption"
    ]
    return {
        "schema": "editmetry.fixture-truth/v1",
        "variant": variant,
        "generator_key": generator_key,
        "fps": FPS,
        "width": width,
        "height": height,
        "frames": FRAMES,
        "duration_s": DURATION_S,
        "shots": [
            {"i": i, "start_f": start, "end_f": end}
            for i, (start, end) in enumerate(zip(starts, ends, strict=True))
        ],
        "motion": motion,
        "text": text_entries,
        "speech": speech,
        "caption_groups": caption_groups,
        "sfx_s": list(SFX_S) if variant not in {"no_sfx", "degraded"} else [],
        "expect": {"dropped_metrics": EXPECTED_DROPS[variant]},
    }


def build(
    out_dir: str | os.PathLike,
    variant: str = "base",
    size: tuple[int, int] = (1080, 1920),
) -> Path:
    """Write one fixture video and truth file, returning the truth path.

    ``variant="all"`` builds every concrete variant and returns the base truth path.
    Existing matching video/truth pairs are reused.
    """
    if variant == "all":
        paths = [build(out_dir, item, size) for item in VARIANTS]
        return paths[0]
    if variant not in VARIANTS:
        raise ValueError(f"unknown fixture variant: {variant}")
    width, height = size
    if width <= 0 or height <= 0 or width % 2 or height % 2:
        raise ValueError("fixture size must contain positive even dimensions")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    video_path = out / f"{variant}.mp4"
    truth_path = out / f"{variant}.truth.json"
    generator_key = _generator_key(variant, size)
    if video_path.is_file() and truth_path.is_file():
        try:
            existing = json.loads(truth_path.read_text(encoding="utf-8"))
            if existing.get("generator_key") == generator_key:
                return truth_path
        except (OSError, json.JSONDecodeError):
            pass

    temp_dir = Path(tempfile.mkdtemp(prefix=f".editmetry-{variant}-", dir=out))
    video_only = temp_dir / "video.mp4"
    mix_path = temp_dir / "mix.wav"
    final_temp = temp_dir / "final.mp4"
    try:
        voice, segments = _synthesize_speech(temp_dir)
        caption_segments = segments or [
            SpeechSegment(i, text, start_s, np.zeros(int(1.8 * SAMPLE_RATE), dtype=np.float32))
            for i, (text, start_s) in enumerate(zip(SENTENCES, SPEECH_STARTS, strict=True))
        ]
        draws = _text_draws(width, height, caption_segments, variant)
        audio = _mix_audio(segments, include_sfx=variant not in {"no_sfx", "degraded"})
        _write_wav(mix_path, audio)
        _render_video(video_only, variant, width, height, draws)
        proc.ffmpeg(
            [
                "-i",
                video_only,
                "-i",
                mix_path,
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-ar",
                str(SAMPLE_RATE),
                "-ac",
                "2",
                "-t",
                f"{DURATION_S:.3f}",
                "-movflags",
                "+faststart",
                final_temp,
            ],
            timeout=180,
        )
        truth = _truth(variant, size, generator_key, voice, segments, draws)
        truth_temp = temp_dir / "truth.json"
        truth_temp.write_text(
            json.dumps(truth, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(final_temp, video_path)
        os.replace(truth_temp, truth_path)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    return truth_path


def _parse_size(value: str) -> tuple[int, int]:
    try:
        width_text, height_text = value.lower().split("x", 1)
        size = (int(width_text), int(height_text))
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError("size must look like 1080x1920") from exc
    if min(size) <= 0 or size[0] % 2 or size[1] % 2:
        raise argparse.ArgumentTypeError("size must contain positive even dimensions")
    return size


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="output directory (media is never committed)")
    parser.add_argument("--variant", choices=(*VARIANTS, "all"), default="base")
    parser.add_argument("--size", type=_parse_size, default=(1080, 1920))
    args = parser.parse_args(argv)
    build(args.out, args.variant, args.size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

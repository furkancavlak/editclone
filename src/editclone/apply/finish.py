"""Sound effects track and picture grade for apply plans (docs/contracts.md section 23).

sfx: events {id, path, at_f, gain_db} placed on the output timeline and mixed under the voice.
grade: ranges {from_f, to_f, exposure, contrast, saturation, temperature, highlights} applied to the recording
frame before any effect stage, so overlays and cards drawn later are never graded.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from editclone import proc
from editclone.apply import plan as plan_mod

SAMPLE_RATE = 48000
DEFAULT_GAIN_DB = -6.0
PEAK_LIMIT = 0.891  # -1 dBTP


def _event_frame(at: Any, words: list[dict], tm: plan_mod.TimeMap, where: str) -> int:
    if isinstance(at, dict):
        seconds = plan_mod.resolve_refs({k: v for k, v in at.items() if k != "offset_f"}, words, tm, where)
        frame = int(round(float(seconds) * tm.fps)) + int(at.get("offset_f", 0))
    else:
        frame = int(at)
    if not 0 <= frame < tm.frames:
        raise ValueError(f"{where}: frame {frame} is outside the output ({tm.frames} frames)")
    return frame


def _check_file(path: Path, where: str) -> str:
    if not path.is_file():
        raise ValueError(f"{where}: sound file does not exist: {path}")
    return str(path)


def resolve_sfx(plan: dict, placed: list, words: list[dict], tm: plan_mod.TimeMap) -> list[dict]:
    """Plan-level sfx plus the `sound` of every placed effect record (unless the placement says "sound": false)."""
    events: list[dict] = []
    for index, raw in enumerate(plan.get("sfx", [])):
        where = f"sfx[{index}]"
        events.append({"id": raw.get("id", f"sfx-{index}"), "path": _check_file(Path(raw["path"]), where),
                       "at_f": _event_frame(raw["at_f"], words, tm, f"{where}.at_f"),
                       "gain_db": float(raw.get("gain_db", DEFAULT_GAIN_DB)), "source": "plan"})
    for placement, renderer, _entry in placed:
        if placement.get("sound") is False:
            continue
        doc = plan_mod.read_json(Path(placement["record_dir"]) / "effect.json")
        for k, item in enumerate(doc.get("sound", [])):
            where = f"effect {placement['effect']!r} sound[{k}]"
            frame = renderer.start_f + int(item.get("at_rel_f", 0))
            if not 0 <= frame < tm.frames:
                continue  # the effect's sound falls outside the output
            events.append({"id": f"{placement['id']}-sound{k}", "path": _check_file(Path(placement["record_dir"]) / item["file"], where),
                           "at_f": frame, "gain_db": float(item.get("gain_db", DEFAULT_GAIN_DB)), "source": placement["id"]})
    return sorted(events, key=lambda e: e["at_f"])


def mix_sfx(voice: Path | None, events: list[dict], tm: plan_mod.TimeMap, work: Path) -> Path:
    """Voice (or silence) + sfx with adelay and amix (normalize=0), then a limiter at -1 dBTP."""
    seconds = tm.frames / tm.fps
    args: list[Any] = ["-v", "error"]
    if voice is not None:
        args += ["-i", voice]
    else:
        args += ["-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo"]
    for event in events:
        args += ["-i", event["path"]]
    fmt = f"aresample={SAMPLE_RATE},aformat=sample_fmts=fltp:channel_layouts=stereo"
    chains = [f"[0:a]{fmt},atrim=end={seconds:.6f},apad[v]"]
    labels = "[v]"
    for i, event in enumerate(events, start=1):
        delay = int(round(event["at_f"] / tm.fps * SAMPLE_RATE))
        chains.append(f"[{i}:a]{fmt},volume={event['gain_db']}dB,adelay={delay}S:all=1[e{i}]")
        labels += f"[e{i}]"
    chains.append(f"{labels}amix=inputs={len(events) + 1}:duration=first:normalize=0,alimiter=limit={PEAK_LIMIT}:level=0,"
                  f"atrim=end={seconds:.6f}[o]")
    mixed = work / "audio-mixed.wav"
    proc.ffmpeg([*args, "-filter_complex", ";".join(chains), "-map", "[o]", "-c:a", "pcm_s16le", "-ar", str(SAMPLE_RATE), mixed])
    return mixed


def check_grade(items: list[dict], frames: int) -> list[dict]:
    out = []
    for index, raw in enumerate(items):
        start, end = int(raw.get("from_f", 0)), int(raw.get("to_f", frames))
        if not 0 <= start < end <= frames:
            raise ValueError(f"grade[{index}]: from_f..to_f {start}..{end} does not fit the output ({frames} frames)")
        out.append({"from_f": start, "to_f": end, "exposure": float(raw.get("exposure", 0.0)),
                    "contrast": float(raw.get("contrast", 1.0)), "saturation": float(raw.get("saturation", 1.0)),
                    "temperature": float(raw.get("temperature", 0.0)), "highlights": float(raw.get("highlights", 0.0))})
    return out


def grade_frame(picture: np.ndarray, g: dict) -> np.ndarray:
    """H x W x 3 uint8 RGB -> graded uint8. exposure in stops; contrast and saturation are factors (1 = unchanged);
    temperature -1..1 warms (+) or cools (-) (values beyond 1 are kelvin-ish, 1000 = 1.0); highlights lifts (+) or
    pulls down (-) the brights."""
    x = picture.astype(np.float32) / 255.0
    if g["exposure"]:
        x *= 2.0 ** g["exposure"]
    temp = g["temperature"]
    if abs(temp) > 1:
        temp = temp / 1000.0
    temp = max(-1.0, min(1.0, temp))
    if temp:
        x[..., 0] *= 1.0 + 0.12 * temp
        x[..., 2] *= 1.0 - 0.12 * temp
    if g["contrast"] != 1.0:
        x = (x - 0.5) * g["contrast"] + 0.5
    luma = x @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    if g["saturation"] != 1.0:
        x = luma[..., None] + (x - luma[..., None]) * g["saturation"]
    if g["highlights"]:
        weight = np.clip((luma - 0.5) * 2.0, 0.0, 1.0)
        x = x + (g["highlights"] * 0.25) * weight[..., None]
    return np.clip(x * 255.0 + 0.5, 0, 255).astype(np.uint8)


def grade_at(items: list[dict], f: int, picture: np.ndarray) -> np.ndarray:
    for g in items:
        if g["from_f"] <= f < g["to_f"]:
            picture = grade_frame(picture, g)
    return picture

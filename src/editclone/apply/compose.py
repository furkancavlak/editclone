"""editclone apply: render an apply plan (editmetry.apply-plan/v1) to OUT/final.mp4 (docs/contracts.md section 23).

The recording is decoded once, in order; every output frame starts as the recording frame the time map names
(sample and hold, no blending) and passes through the placed effects stage by stage (recipe.STAGES). Picture is
encoded frame by frame without intermediate files; sound is the recording's sound cut with the same time map.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

from editclone import cache, proc
from editclone.apply import plan as plan_mod
from editclone.apply import object_trace
from editclone.apply.recipe import STAGES, ApplyContext, factory
from editclone.library.store import root as library_root

ALLOWED_STATUS = {"accepted"}


def _recording_info(path: Path) -> dict[str, Any]:
    payload = proc.ffprobe_json(path, entries="stream=codec_type,width,height,r_frame_rate,avg_frame_rate:format=duration")
    streams = payload.get("streams", [])
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"the recording has no video stream: {path}")
    rate = video.get("r_frame_rate") or video.get("avg_frame_rate") or "0/1"
    fps = float(Fraction(rate)) if rate and rate != "0/0" else 0.0
    if fps <= 0:
        raise ValueError(f"cannot read the recording's frame rate: {path}")
    return {"width": int(video["width"]), "height": int(video["height"]), "fps": fps,
            "duration_s": float(payload.get("format", {}).get("duration") or 0.0),
            "has_audio": any(item.get("codec_type") == "audio" for item in streams)}


class _Reader:
    """Decode the recording once, forward only, scaled and centre-cropped to the output size (RGB)."""

    def __init__(self, path: Path, width: int, height: int):
        self.width, self.height = width, height
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos+accurate_rnd+full_chroma_int:"
              f"in_color_matrix=bt709:in_range=tv:out_range=full,crop={width}:{height},format=rgb24")
        self.proc = proc.popen([proc.tool("ffmpeg"), "-v", "error", "-nostdin", "-i", path, "-vf", vf, "-f", "rawvideo", "-"],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.index = -1
        self.current: np.ndarray | None = None

    def get(self, n: int) -> np.ndarray:
        if n < self.index:
            raise ValueError("kept ranges must move forward through the recording")
        size = self.width * self.height * 3
        while self.index < n:
            buffer = self.proc.stdout.read(size) if self.proc.stdout else b""
            if len(buffer) < size:
                if self.current is None:
                    raise ValueError("the recording has no decodable frames")
                return self.current  # past the end: hold the last frame
            self.current = np.frombuffer(buffer, np.uint8).reshape(self.height, self.width, 3)
            self.index += 1
        assert self.current is not None
        return self.current

    def close(self) -> None:
        if self.proc.stdout:
            self.proc.stdout.close()
        self.proc.kill()
        self.proc.wait()


def _loudnorm_stats(stderr: str) -> dict[str, Any]:
    matches = re.findall(r"\{\s*\"input_i\".*?\}", stderr, flags=re.DOTALL)
    if not matches:
        raise ValueError("ffmpeg loudnorm did not report measurements")
    return json.loads(matches[-1])


def _render_audio(recording: Path, tm: plan_mod.TimeMap, work: Path, loudness: float | None) -> Path:
    labels = "".join(f"[s{i}]" for i in range(len(tm.ranges)))
    chains = [f"[0:a:0]asplit={len(tm.ranges)}{labels}" if len(tm.ranges) > 1 else "[0:a:0]anull[s0]"]
    for i, item in enumerate(tm.ranges):
        end = item.raw_start_s + (item.out_end_f - item.out_start_f) / tm.fps
        chains.append(f"[s{i}]atrim=start={item.raw_start_s:.6f}:end={end:.6f},asetpts=PTS-STARTPTS[k{i}]")
    joined = "".join(f"[k{i}]" for i in range(len(tm.ranges)))
    chains.append(f"{joined}concat=n={len(tm.ranges)}:v=0:a=1,apad,atrim=end={tm.frames / tm.fps:.6f}[o]")
    conformed = work / "audio-conformed.wav"
    proc.ffmpeg(["-v", "error", "-i", recording, "-filter_complex", ";".join(chains), "-map", "[o]",
                 "-c:a", "pcm_s16le", "-ar", "48000", conformed])
    if loudness is None:
        return conformed
    target = f"I={loudness}:TP=-1.0:LRA=11"
    first = proc.ffmpeg(["-i", conformed, "-af", f"loudnorm={target}:print_format=json", "-f", "null", "-"])
    stats = _loudnorm_stats(first.stderr)
    measured = (f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:measured_LRA={stats['input_lra']}:"
                f"measured_thresh={stats['input_thresh']}:offset={stats['target_offset']}:linear=true")
    normalized = work / "audio-normalized.wav"
    proc.ffmpeg(["-v", "error", "-i", conformed, "-af", f"loudnorm={target}:{measured},aresample=48000",
                 "-c:a", "pcm_s16le", "-ar", "48000", normalized])
    return normalized


def _check_effect(record_dir: Path, effect: str, allow: dict) -> dict:
    path = record_dir / "effect.json"
    if not path.is_file():
        raise ValueError(f"effect {effect!r} is not in the library ({record_dir.parent})")
    doc = plan_mod.read_json(path)
    status = doc.get("status")
    if status == "described" or doc.get("class") == "not_reproducible":
        raise ValueError(f"effect {effect!r} is only described (not reproducible); it cannot be applied")
    if status == "draft" and not allow.get("draft"):
        raise ValueError(f"effect {effect!r} is a draft; the owner has not accepted it (allow.draft to try it anyway)")
    if doc.get("generalization", {}).get("verdict") != "general" and not allow.get("this_clip_only"):
        raise ValueError(f"effect {effect!r} works only on the clip it was learned from (allow.this_clip_only to try it anyway)")
    return doc


def choose_editor(plan: dict, lib: Path, editor: str | None) -> str | None:
    """The editor this edit is in the style of: --editor, else the plan's. They must agree; a named editor must exist."""
    planned = plan.get("editor")
    if editor and planned and editor != planned:
        raise ValueError(f"--editor {editor!r} does not match the plan's editor {planned!r}")
    if editor:
        from editclone.library.profile import editor_dir

        editor_dir(lib, editor)
    return editor or planned


def build(plan_path: str | Path, out_dir: str | Path, library: str | None = None,
          editor: str | None = None) -> tuple[dict, plan_mod.TimeMap, list, ApplyContext]:
    """Resolve a plan into (plan, time map, [(placement, renderer, entry)], context) without rendering."""
    plan = plan_mod.load_plan(plan_path)
    out = Path(out_dir)
    lib = Path(plan["library"]) if plan.get("library") else library_root(library)
    plan["editor"] = choose_editor(plan, lib, editor)
    output = plan["output"]
    tm = plan_mod.TimeMap(plan["keep"], output["fps"], output.get("frames"))
    words = plan_mod.load_words(plan["recording"].get("words"))
    ctx = ApplyContext(width=output["width"], height=output["height"], fps=output["fps"], frames=tm.frames,
                       work_dir=out / "work", words=plan_mod.words_on_output(words, tm))
    overrides, _name = plan_mod.load_overrides(plan, lib)
    allow = plan.get("allow", {})
    placed: list[tuple[dict, Any, str]] = []
    for index, raw in enumerate(plan["placements"]):
        where = f"placements[{index}]"
        effect = raw["effect"]
        record_dir = lib / "effects" / effect
        _check_effect(record_dir, effect, allow)
        at_f = raw["at_f"] if "at_f" in raw else plan_mod.word_frame(raw["at_word"], words, tm, f"{where}.at_word")
        until_f = raw.get("until_f")
        if "until_word" in raw:
            until_f = plan_mod.word_frame(raw["until_word"], words, tm, f"{where}.until_word")
        if at_f >= tm.frames:
            raise ValueError(f"{where}.at_f: frame {at_f} is outside the output ({tm.frames} frames)")
        if until_f is not None and until_f <= at_f:
            raise ValueError(f"{where}: until must come after at")
        params = plan_mod.resolve_refs(raw.get("params", {}), words, tm, f"{where}.params")
        assignments = dict(plan_mod.resolve_refs(raw.get("set", {}), words, tm, f"{where}.set"))
        applied = []
        for item in plan_mod.overrides_for(overrides, raw):
            params = plan_mod.deep_merge(params, plan_mod.resolve_refs(item.get("params", {}), words, tm, f"overrides.{effect}"))
            assignments.update(plan_mod.resolve_refs(item.get("set", {}), words, tm, f"overrides.{effect}"))
            applied.append(item.get("reason", "owner override"))
        placement = {"id": raw["id"], "effect": effect, "at_f": int(at_f), "until_f": int(until_f) if until_f is not None else None,
                     "params": params, "set": assignments, "options": raw.get("options", {}), "record_dir": record_dir,
                     "rule": raw.get("rule"), "overrides": applied, "decorative": bool(raw.get("decorative", False))}
        make, entry = factory(record_dir, effect)
        renderer = make(ctx, placement)
        if getattr(renderer, "stage", None) not in STAGES:
            raise ValueError(f"{where}: renderer stage must be one of {', '.join(STAGES)}")
        if not 0 <= renderer.start_f < renderer.end_f <= tm.frames:
            raise ValueError(f"{where}: effect span {renderer.start_f}-{renderer.end_f} does not fit the output")
        placed.append((placement, renderer, entry))
    for stage in ("source", "transform"):
        spans = sorted((r.start_f, r.end_f, p["id"]) for p, r, _e in placed if r.stage == stage)
        for (a0, a1, a_id), (b0, _b1, b_id) in zip(spans, spans[1:]):
            if b0 < a1:
                raise ValueError(f"placements {a_id} and {b_id}: two {stage} effects overlap at frame {b0}")
    object_trace.validate(plan.get("visual_checks", []), {p["id"] for p, _, _ in placed},
                          tm.frames, ctx.width, ctx.height)
    return plan, tm, placed, ctx


def apply(plan_path: str | Path, out_dir: str | Path, library: str | None = None, draft: bool = False,
          editor: str | None = None) -> Path:
    """Render an apply plan to OUT/final.mp4 and OUT/apply-log.json."""
    started = time.perf_counter()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    plan_digest = cache.file_sha256(plan_path)
    plan, tm, placed, ctx = build(plan_path, out, library, editor)
    if cache.file_sha256(plan_path) != plan_digest:
        raise ValueError("apply plan changed while building the render")
    ctx.work_dir.mkdir(parents=True, exist_ok=True)
    recording = Path(plan["recording"]["path"])
    info = _recording_info(recording)
    for _placement, renderer, _entry in placed:
        renderer.prepare()
    output = plan["output"]
    audio = _render_audio(recording, tm, ctx.work_dir, output.get("loudness_lufs", -14.0)) if info["has_audio"] else None
    final = out / "final.mp4"
    checks = plan.get("visual_checks", [])
    trace = object_trace.ObjectTrace(out, checks, ctx) if checks else None
    quality = ["-crf", "23", "-preset", "ultrafast"] if draft else ["-crf", "16", "-preset", "medium"]
    command: list[Any] = [proc.tool("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{ctx.width}x{ctx.height}", "-r", str(ctx.fps), "-i", "-"]
    if audio is not None:
        command += ["-i", audio, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "256k"]
    command += ["-vf", "scale=out_color_matrix=bt709:out_range=tv:in_range=full,format=yuv420p", "-c:v", "libx264", *quality,
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                "-t", f"{tm.frames / tm.fps:.6f}", "-movflags", "+faststart", final]
    order = sorted(range(len(placed)), key=lambda i: (STAGES.index(placed[i][1].stage), i))
    reader = _Reader(recording, ctx.width, ctx.height)
    encoder = proc.popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    frames_log: list[dict] = []
    try:
        for f in range(tm.frames):
            raw_f = tm.raw_frame(f, info["fps"])
            picture = reader.get(raw_f)
            active = []
            for i in order:
                placement, renderer, _entry = placed[i]
                if renderer.start_f <= f < renderer.end_f:
                    picture = renderer.frame(f, picture)
                    active.append(placement["id"])
            frames_log.append({"f": f, "raw_f": raw_f, "layers": active})
            if trace:
                trace.capture(f, [(placed[i][0], placed[i][1]) for i in order if placed[i][0]["id"] in active])
            assert encoder.stdin is not None
            encoder.stdin.write(np.ascontiguousarray(picture, dtype=np.uint8).tobytes())
    except BrokenPipeError as exc:
        raise proc.ProcError(command, encoder.poll(), "encoder stopped early") from exc
    finally:
        reader.close()
        if encoder.stdin:
            encoder.stdin.close()
        tail = encoder.stderr.read().decode("utf-8", "replace") if encoder.stderr else ""
        code = encoder.wait()
    if code != 0:
        raise proc.ProcError(command, code, " | ".join(tail.strip().splitlines()[-6:]))
    log = {
        "schema": "editmetry.apply-log/v1",
        "plan_sha256": plan_digest,
        "recording": {"fps": info["fps"], "width": info["width"], "height": info["height"], "has_audio": info["has_audio"]},
        "output": {"width": ctx.width, "height": ctx.height, "fps": ctx.fps, "frames": tm.frames,
                   "loudness_lufs": output.get("loudness_lufs", -14.0) if audio is not None else None},
        "time_map": tm.to_json(),
        "placements": [{"id": p["id"], "effect": p["effect"], "stage": r.stage, "start_f": r.start_f, "end_f": r.end_f,
                        "entry": entry, "rule": p.get("rule"), "overrides": p["overrides"],
                        "decorative": p["decorative"]} for p, r, entry in placed],
        "words": ctx.words,
        "frames": frames_log,
        "wall_s": round(time.perf_counter() - started, 1),
    }
    if trace:
        log.update(trace.finish(log["plan_sha256"], final))
    (out / "apply-log.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    return final


def main(args: Any) -> int:
    """CLI entry point for ``editclone apply``."""
    plan_path = Path(args.plan_json)
    if not plan_path.is_file():
        print(f"editclone: apply plan does not exist: {plan_path} / uygulama planı yok: {plan_path}", file=sys.stderr)
        return 2
    try:
        final = apply(plan_path, Path(args.out), getattr(args, "library", None), bool(getattr(args, "draft", False)),
                      getattr(args, "editor", None))
    except proc.ToolMissing as exc:
        print(f"editclone: {exc}", file=sys.stderr)
        return 2
    except (ValueError, OSError, proc.ProcError) as exc:
        message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        print(f"editclone: apply failed: {message} / uygulama başarısız: {message}", file=sys.stderr)
        return 1
    print(final)
    return 0

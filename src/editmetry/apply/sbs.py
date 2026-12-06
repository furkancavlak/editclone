"""editmetry sbs: two videos side by side with labels and frame numbers (optionally a third panel with the
difference), for an owner to judge a re-drawing against its reference or one version against another.

Both videos are shown at the height of B (A is scaled with Lanczos, aspect kept), frame-aligned from their first
frames at B's frame rate. Each panel carries a label row: its name and the frame number. Sound is B's.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from editmetry import proc

_FONT_CANDIDATES = (
    "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial.ttf",
)


def _font(explicit: str | None) -> str:
    if explicit:
        if not Path(explicit).is_file():
            raise ValueError(f"font file does not exist: {explicit}")
        return explicit
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    raise ValueError("no label font found; pass --font FILE")


def _escape_path(path: str) -> str:
    return path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _video(path: Path) -> dict[str, Any]:
    payload = proc.ffprobe_json(path, entries="stream=codec_type,width,height,r_frame_rate")
    streams = payload.get("streams", [])
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"no video stream: {path}")
    num, _, den = str(video.get("r_frame_rate", "30/1")).partition("/")
    fps = float(num) / float(den or 1)
    return {"width": int(video["width"]), "height": int(video["height"]), "fps": fps,
            "audio": any(item.get("codec_type") == "audio" for item in streams)}


_FILTERS: dict[str, set[str]] = {}


def ffmpeg_filters() -> set[str]:
    """Names of the filters this FFmpeg build has (cached). Some builds come without libfreetype, hence without drawtext."""
    exe = proc.tool("ffmpeg")
    if exe not in _FILTERS:
        listing = proc.run([exe, "-hide_banner", "-filters"], timeout=60, check=False).stdout
        _FILTERS[exe] = {parts[1] for parts in (line.split() for line in listing.splitlines()) if len(parts) >= 3 and len(parts[0]) <= 3}
    return _FILTERS[exe]


def side_by_side(a: Path, b: Path, out: Path, labels: tuple[str, str] = ("A", "B"), diff: bool = False,
                 font: str | None = None, start_f: int = 0, end_f: int | None = None, use_drawtext: bool | None = None) -> Path:
    """Write A | B (| difference x4) to *out*; returns *out*.

    Labels are drawn by FFmpeg's drawtext when the build has it, else frame by frame with Pillow (same picture)."""
    info_a, info_b = _video(a), _video(b)
    height = info_b["height"] - info_b["height"] % 2
    width_b = info_b["width"] - info_b["width"] % 2
    width_a = int(round(info_a["width"] * height / info_a["height"] / 2)) * 2
    fps = info_b["fps"]
    band = max(28, int(round(height * 0.018)) * 2)  # even: yuv420p needs even sizes
    size = max(14, int(round(band * 0.6)))
    if use_drawtext is None:
        use_drawtext = "drawtext" in ffmpeg_filters()
    fontpath = _font(font) if use_drawtext or font else _font_or_none()
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    names = list(labels) + (["difference x4"] if diff else [])
    widths = [width_a, width_b] + ([width_b] if diff else [])
    with tempfile.TemporaryDirectory(prefix="editmetry-sbs-") as tmp:
        work = Path(tmp)
        trim = f"trim=start_frame={start_f}" + (f":end_frame={end_f}" if end_f is not None else "") + ",setpts=PTS-STARTPTS"
        chains = [
            f"[0:v]fps={fps:.6f},{trim},scale={width_a}:{height}:flags=lanczos,setsar=1,format=rgb24[a]",
            f"[1:v]fps={fps:.6f},{trim},scale={width_b}:{height}:flags=lanczos,setsar=1,format=rgb24[b]",
        ]
        panels = ["a", "b"]
        if diff:
            chains[0] = chains[0].replace("[a]", ",split[a][ad]")
            chains[1] = chains[1].replace("[b]", ",split[b][bd]")
            chains.append(f"[ad]scale={width_b}:{height}:flags=lanczos[ad2]")
            chains.append("[ad2][bd]blend=all_mode=difference,lutrgb=r='min(val*4,255)':g='min(val*4,255)':b='min(val*4,255)'[d]")
            panels.append("d")
        labelled = []
        for index, panel in enumerate(panels):
            label = ""
            if use_drawtext:
                (work / f"label{index}.txt").write_text(f"{names[index]}   f%{{eif:n+{start_f}:d}}", encoding="utf-8")
                label = (f",drawtext=fontfile='{_escape_path(fontpath)}':fontsize={size}:fontcolor=white:x={band // 3}:"
                         f"y={(band - size) // 2}:expansion=normal:textfile=label{index}.txt")
            chains.append(f"[{panel}]pad=iw:ih+{band}:0:{band}:color=0x1e1e1e{label}[l{index}]")
            labelled.append(f"[l{index}]")
        chains.append(f"{''.join(labelled)}hstack=inputs={len(labelled)}:shortest=1,format={'yuv420p' if use_drawtext else 'rgb24'}[v]")
        graph = ";".join(chains)
        ffmpeg = proc.tool("ffmpeg")
        inputs: list[Any] = ["-i", os.fspath(a.resolve()), "-i", os.fspath(b.resolve())]
        with_audio = info_b["audio"] and start_f == 0 and end_f is None
        encode: list[Any] = ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", os.fspath(out.resolve())]
        if use_drawtext:
            # the graph goes inline: -filter_complex_script was deprecated in FFmpeg 7.1 and is gone from some builds
            command: list[Any] = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[v]"]
            if with_audio:
                command += ["-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
            proc.run(command + encode, cwd=work, timeout=3600)
        else:
            _labels_with_pillow(ffmpeg, inputs, graph, b, with_audio, encode, names, widths, height + band, band, size, fps, fontpath, start_f)
    return out


def _font_or_none() -> str | None:
    try:
        return _font(None)
    except ValueError:
        return None


def _labels_with_pillow(ffmpeg: str, inputs: list, graph: str, b: Path, with_audio: bool, encode: list, names: list[str],
                        widths: list[int], height: int, band: int, size: int, fps: float, fontpath: str | None, start_f: int) -> None:
    """FFmpeg without drawtext: decode the stacked panels to raw RGB, draw each label row with Pillow, encode again."""
    import subprocess

    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    width = sum(widths)
    try:
        font = ImageFont.truetype(fontpath, size) if fontpath else ImageFont.load_default(size)
    except (OSError, TypeError):
        font = ImageFont.load_default()
    decode = proc.popen([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[v]",
                         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    enc_cmd: list[Any] = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{width}x{height}", "-r", f"{fps:.6f}", "-i", "-"]
    if with_audio:
        enc_cmd += ["-i", os.fspath(b.resolve()), "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    encoder = proc.popen(enc_cmd + encode, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    frame_bytes = width * height * 3
    n = 0
    try:
        assert decode.stdout is not None and encoder.stdin is not None
        while True:
            raw = decode.stdout.read(frame_bytes)
            if len(raw) < frame_bytes:
                break
            picture = Image.fromarray(np.frombuffer(raw, np.uint8).reshape(height, width, 3))
            draw = ImageDraw.Draw(picture)
            x = 0
            for name, w in zip(names, widths):
                draw.text((x + band // 3, (band - size) // 2), f"{name}   f{n + start_f}", fill=(255, 255, 255), font=font)
                x += w
            encoder.stdin.write(picture.tobytes())
            n += 1
    finally:
        if encoder.stdin:
            encoder.stdin.close()
        decode.wait(timeout=3600)
        err = encoder.stderr.read().decode("utf-8", "replace") if encoder.stderr else ""
        encoder.wait(timeout=3600)
    if decode.returncode or encoder.returncode or n == 0:
        raise proc.ProcError([ffmpeg], encoder.returncode or decode.returncode, err.strip()[-300:] or "no frames decoded")


def main(args: Any) -> int:
    """CLI entry point for ``editmetry sbs``."""
    a, b = Path(args.a), Path(args.b)
    for path in (a, b):
        if not path.is_file():
            print(f"editmetry: video does not exist: {path} / video yok: {path}", file=sys.stderr)
            return 2
    labels = tuple(args.labels.split(",", 1)) if getattr(args, "labels", None) else (a.stem, b.stem)
    if len(labels) != 2:
        print("editmetry: --labels needs two names: A,B / --labels iki ad ister: A,B", file=sys.stderr)
        return 2
    start_f, end_f = 0, None
    if getattr(args, "range", None):
        try:
            first, last = args.range.split("-", 1)
            start_f, end_f = int(first), int(last)
        except ValueError:
            print("editmetry: --range must be A-B / --range A-B olmalı", file=sys.stderr)
            return 2
    try:
        out = side_by_side(a, b, Path(args.out), labels, bool(getattr(args, "diff", False)), getattr(args, "font", None), start_f, end_f)
    except proc.ToolMissing as exc:
        print(f"editmetry: {exc}", file=sys.stderr)
        return 2
    except (ValueError, OSError, proc.ProcError) as exc:
        message = str(exc).splitlines()[0]
        print(f"editmetry: side by side failed: {message} / yan yana başarısız: {message}", file=sys.stderr)
        return 1
    print(out)
    return 0

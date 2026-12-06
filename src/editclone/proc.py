"""Run external programs (ffmpeg, ffprobe, node). The only place that starts a subprocess.

Arguments are always a list, never a shell string, so paths with spaces and non-ASCII letters are safe.
Output is decoded as UTF-8 with replacement. A failing program raises ProcError carrying the last lines of its stderr.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Sequence

from editclone import paths

ENV_OVERRIDE = {"ffmpeg": "FFMPEG", "ffprobe": "FFPROBE", "node": "NODE"}   # paths.setting names: EDITCLONE_FFMPEG, ...


class ToolMissing(RuntimeError):
    """A required external program is not installed or not on PATH."""


class ProcError(RuntimeError):
    def __init__(self, cmd: Sequence[str], returncode: int | None, tail: str):
        self.cmd, self.returncode, self.tail = list(cmd), returncode, tail
        super().__init__(f"{Path(cmd[0]).name} failed (exit {returncode}): {tail}")


def tool(name: str) -> str:
    """Absolute path of an external program. Honors EDITCLONE_FFMPEG / EDITCLONE_FFPROBE / EDITCLONE_NODE."""
    override = paths.setting(ENV_OVERRIDE[name], "") if name in ENV_OVERRIDE else ""
    found = override if override and Path(override).exists() else shutil.which(name)
    if not found:
        raise ToolMissing(f"'{name}' was not found. Install it and make sure it is on PATH. / '{name}' bulunamadı. Kurup PATH'e ekleyin.")
    return found


def run(cmd: Sequence[str | os.PathLike], *, timeout: float | None = None, check: bool = True, cwd: str | os.PathLike | None = None,
        env: dict[str, str] | None = None, stdin: bytes | None = None) -> subprocess.CompletedProcess[str]:
    """Run a program and capture stdout/stderr as text. Raises ProcError on a non-zero exit (check=True) or a timeout."""
    argv = [os.fspath(c) for c in cmd]
    try:
        r = subprocess.run(argv, capture_output=True, timeout=timeout, cwd=cwd, env=env, input=stdin)
    except subprocess.TimeoutExpired as e:
        raise ProcError(argv, None, f"timed out after {timeout} s") from e
    out = subprocess.CompletedProcess(argv, r.returncode, (r.stdout or b"").decode("utf-8", "replace"), (r.stderr or b"").decode("utf-8", "replace"))
    if check and out.returncode != 0:
        tail = " | ".join(out.stderr.strip().splitlines()[-6:])
        raise ProcError(argv, out.returncode, tail)
    return out


def popen(cmd: Sequence[str | os.PathLike], *, stdin: int | None = None, stdout: int | None = None, stderr: int | None = None,
          cwd: str | os.PathLike | None = None, env: dict[str, str] | None = None) -> subprocess.Popen[bytes]:
    """Start a program for streaming (raw frames into ffmpeg's stdin, long renders with progress). Byte pipes; the caller waits and closes."""
    return subprocess.Popen([os.fspath(c) for c in cmd], stdin=stdin, stdout=stdout, stderr=stderr, cwd=cwd, env=env)


def ffmpeg(args: Sequence[str | os.PathLike], *, timeout: float | None = 1800, check: bool = True) -> subprocess.CompletedProcess[str]:
    """ffmpeg with -hide_banner -nostdin -y prepended. stderr holds ffmpeg's log (filters such as loudnorm print there)."""
    return run([tool("ffmpeg"), "-hide_banner", "-nostdin", "-y", *args], timeout=timeout, check=check)


def ffprobe_json(path: str | os.PathLike, *, entries: str = "format:stream", timeout: float | None = 120) -> dict:
    """ffprobe's JSON for a media file: {"format": {...}, "streams": [...]}."""
    r = run([tool("ffprobe"), "-v", "error", "-show_entries", entries, "-of", "json", os.fspath(path)], timeout=timeout)
    return json.loads(r.stdout)

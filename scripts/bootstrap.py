#!/usr/bin/env python3
"""One-step setup of the engine on this computer. Idempotent: a second run checks and skips (seconds).

Run by the launcher (`bin/editclone setup`) or directly with any Python 3.10+:  python scripts/bootstrap.py

Two ways the code reaches a computer, one setup for both:
  - as a Claude Code plugin (Claude Code copies it under ~/.claude/plugins/ and puts bin/ on the PATH);
  - as a plain clone (INSTALL.md: Claude clones the repository to ~/editclone). Then step 0 copies skill/ into
    Claude Code's skills folder and writes this clone's launcher path into the copy, so the skill can call the
    engine without anything on the PATH. `--install-skill` / `--no-install-skill` override the automatic choice.

What it does, each step skipped when already done:
  0. plain clone only: installs the skill (~/.claude/skills/<name>/, a copy, never a link)
  1. finds Python 3.12+ (installs it user-level with uv / winget / brew when none is there)
  2. creates a virtual environment in the per-user folder (~/.editclone/venv; EDITCLONE_HOME moves it)
  3. installs the engine from this plugin folder, editable, with the ocr, loudness and matte extras
  4. sets the library folder (~/editclone-library) unless EDITCLONE_LIBRARY is set
  5. finds FFmpeg (a full build); installs it with winget (Windows) or brew (macOS) when missing
  6. finds Node.js 22.19+, else unpacks the official portable Node into ~/.editclone/tools;
     installs HyperFrames (package-lock.json) into this plugin folder and its headless Chrome
  7. downloads the speech model (faster-whisper large-v3-turbo, ~1.6 GB) into the Hugging Face cache
  8. picks the speech device: GPU only when a real transcription on it works (installs the CUDA
     libraries into the venv when a GPU is there but they are missing), else CPU
  9. downloads pinned person-matting models with their licence NOTICE
 10. downloads the EasyOCR weights for the text gate
 11. ends with `editclone doctor`

The engine itself never downloads anything; this script is the one place that does, and only here.
Settings it decides are written to ~/.editclone/config.json ("env"); the launcher applies them, and a
variable the user set in the environment always wins.

Exit codes: 0 ready · 1 not ready (see the doctor lines) · 2 a system tool needs the user (one command
is printed after "ASK THE USER TO RUN") · 3 a step failed (the error is printed).
Standard library only; runs on Python 3.10+.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import product as P  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]      # the plugin folder (changes on every plugin update) or the clone
SETUP_VERSION = 2                                # bump when an existing setup must re-run after an update
WIN = os.name == "nt"
MAC = sys.platform == "darwin"
EXTRAS_DEFAULT = ("ocr", "loudness", "matte")
NODE_FALLBACK = "v22.19.0"
TORCH_CPU_INDEX = "https://download.pytorch.org/whl/cpu"
OCR_FILES = ("craft_mlt_25k.pth", "english_g2.pth", "latin_g2.pth")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
except (AttributeError, ValueError):
    pass


class StepError(RuntimeError):
    """A step failed in a way a re-run will not fix by itself."""


class NeedsHuman(RuntimeError):
    """A system tool is missing and cannot be installed without the user (admin rights, a prompt)."""

    def __init__(self, what: str, command: str):
        super().__init__(what)
        self.what, self.command = what, command


# ---------------------------------------------------------------- places, config, log

def home() -> Path:
    return P.home()


def venv_dir() -> Path:
    return home() / "venv"


def venv_python() -> Path:
    return venv_dir() / ("Scripts/python.exe" if WIN else "bin/python")


def config_path() -> Path:
    return home() / "config.json"


def load_config() -> dict:
    try:
        cfg = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(cfg, dict):
        return {}
    if isinstance(cfg.get("env"), dict):
        P.adopt_legacy_settings(cfg["env"])   # a config written under the first name
    return cfg


def save_config(cfg: dict) -> None:
    home().mkdir(parents=True, exist_ok=True)
    tmp = config_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, config_path())


_LOG: list[Path] = []


def _log(text: str) -> None:
    if not _LOG:
        return
    try:
        with _LOG[0].open("a", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass


def say(msg: str) -> None:
    line = "[%s setup] %s" % (P.PACKAGE, msg)
    print(line, flush=True)
    _log(line)


def child_env(cfg: dict | None = None, extra: dict | None = None) -> dict:
    """Environment for programs we start: no foreign venv, UTF-8, quiet downloads, the config's settings."""
    env = P.adopt_legacy_settings(dict(os.environ))
    for k in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "__PYVENV_LAUNCHER__"):
        env.pop(k, None)
    env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1"})
    for k, v in ((cfg or {}).get("env") or {}).items():
        env.setdefault(k, v)
    env.update(extra or {})
    return env


def run(cmd: list, *, env: dict | None = None, cwd: Path | None = None, check: bool = True, capture: bool = False,
        timeout: float | None = None, show=None):
    """Run a program (list of arguments, never a shell string). Streams its output; `show` filters what is printed."""
    argv = [os.fspath(c) for c in cmd]
    _log("$ " + " ".join(argv))
    if capture:
        try:
            r = subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=timeout)
        except FileNotFoundError as exc:
            raise StepError("%s not found" % argv[0]) from exc
        _log(r.stdout.rstrip())
        _log(r.stderr.rstrip())
        if check and r.returncode:
            raise StepError("%s failed (exit %s): %s" % (Path(argv[0]).name, r.returncode, (r.stderr or r.stdout).strip()[-800:]))
        return r
    try:
        p = subprocess.Popen(argv, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace")
    except FileNotFoundError as exc:
        raise StepError("%s not found" % argv[0]) from exc
    tail: list[str] = []
    assert p.stdout is not None
    for raw in p.stdout:
        line = raw.rstrip("\r\n")
        _log(line)
        tail = (tail + [line])[-40:]
        if line.strip() and (show is None or show(line)):
            print("    " + line[-300:], flush=True)
    rc = p.wait()
    if check and rc:
        raise StepError("%s failed (exit %s):\n%s" % (Path(argv[0]).name, rc, "\n".join(tail[-20:])))
    return rc


def _pip_line(line: str) -> bool:
    return line.startswith(("Collecting", "Installing collected", "Successfully", "ERROR", "error", "WARNING: Failed")) \
        or "Downloading" in line and ("MB" in line or "GB" in line)


# ---------------------------------------------------------------- fingerprints (what makes a setup current)

def engine_fingerprint(extras) -> str:
    h = hashlib.sha256()
    h.update((ROOT / "pyproject.toml").read_bytes())
    h.update(("|%s|%s|%d" % (ROOT, ",".join(sorted(extras)), SETUP_VERSION)).encode("utf-8"))
    return h.hexdigest()[:16]


def hyperframes_cli(root: Path = ROOT) -> Path:
    return root / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"


def hyperframes_wanted(root: Path = ROOT) -> str:
    try:
        return json.loads((root / "package.json").read_text(encoding="utf-8"))["dependencies"]["hyperframes"]
    except (OSError, ValueError, KeyError):
        return ""


def hyperframes_installed(root: Path = ROOT) -> str:
    try:
        return json.loads((root / "node_modules" / "hyperframes" / "package.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return ""


def is_installed(cfg: dict | None = None) -> bool:
    """Cheap check the launcher runs before every command: the environment is installed for THIS plugin folder.
    Whether doctor said READY is kept apart (cfg["ready"]): a missing FFmpeg must not re-run the setup on every command."""
    cfg = load_config() if cfg is None else cfg
    extras = cfg.get("extras", list(EXTRAS_DEFAULT))
    return venv_python().is_file() and cfg.get("root") == str(ROOT) \
        and cfg.get("engine_fp") == engine_fingerprint(extras) and hyperframes_cli().is_file() \
        and hyperframes_installed() == hyperframes_wanted() and skill_current(cfg)


# ---------------------------------------------------------------- 0 the skill (plain clone only)

SKILL_SRC = ROOT / "skill"
ENGINE_NOTE = "ENGINE.md"                       # written into the installed copy; marks the folder as ours to replace
ENGINE_MARK = "<!-- installed by scripts/bootstrap.py; replaced on every setup, do not edit -->"
BLOCK_START, BLOCK_END = "<!-- engine-command -->", "<!-- /engine-command -->"
SKILL_FORMAT = 1                                # bump when the installed copy must be rewritten after an update


def running_as_plugin(root: Path = ROOT) -> bool:
    """True when Claude Code installed this folder as a plugin (then bin/ is on the PATH and the skill is loaded
    from here); False for a plain clone."""
    env = os.environ.get("CLAUDE_PLUGIN_ROOT", "")
    try:
        if env and Path(env).resolve() == root.resolve():
            return True
    except OSError:
        pass
    parts = [p.lower() for p in root.resolve().parts]
    return any(a == "plugins" and b in ("cache", "marketplaces") for a, b in zip(parts, parts[1:]))


def skill_name(src: Path = SKILL_SRC) -> str:
    """The skill's `name:` from its frontmatter (one place for the name: skill/SKILL.md)."""
    text = (src / "SKILL.md").read_text(encoding="utf-8")
    m = re.search(r"^name:\s*([A-Za-z0-9._-]+)\s*$", text.split("\n---", 1)[0], re.M)
    if not m:
        raise StepError("skill/SKILL.md has no `name:` in its frontmatter")
    return m.group(1)


def claude_dir() -> Path:
    """Claude Code's per-user folder (CLAUDE_CONFIG_DIR moves it, like Claude Code itself)."""
    d = os.environ.get("CLAUDE_CONFIG_DIR", "")
    return Path(d).expanduser() if d else Path.home() / ".claude"


def skill_target() -> Path:
    return claude_dir() / "skills" / skill_name()


def launchers(root: Path = ROOT) -> dict:
    """The engine command of this folder by its full path: the bin/ file name is the command name."""
    cmd = sorted(root.glob("bin/*.cmd"))
    name = cmd[0].stem if cmd else P.PACKAGE
    out = {"name": name, "bash": 'sh "%s"' % (root / "bin" / name).as_posix()}
    if WIN:
        out["powershell"] = '& "%s"' % (root / "bin" / (name + ".cmd"))
    return out


def skill_fingerprint(root: Path = ROOT) -> str:
    h = hashlib.sha256(("%s|%s|%d" % (root, claude_dir(), SKILL_FORMAT)).encode("utf-8"))
    src = root / "skill"
    for p in sorted(src.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(p.relative_to(src).as_posix().encode("utf-8") + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()[:16]


def skill_current(cfg: dict) -> bool:
    """Plain clone: the installed copy exists and was made from the skill/ that is here now (a `git pull` that changed
    the skill makes the launcher run the setup again, which copies it again). Plugin: nothing to check."""
    sk = cfg.get("skill")
    if not sk:
        return True
    return (Path(sk.get("dir", "")) / "SKILL.md").is_file() and sk.get("fp") == skill_fingerprint()


def _note_fingerprint(folder: Path) -> str:
    try:
        m = re.search(r"^fingerprint: (\w+)$", (folder / ENGINE_NOTE).read_text(encoding="utf-8"), re.M)
    except OSError:
        return ""
    return m.group(1) if m else ""


def _plain_block(lines: dict) -> str:
    rows = ["In this installation `%s` is NOT on the PATH. Every `%s <command>` in this skill and its briefs means:"
            % (lines["name"], lines["name"]), ""]
    rows.append("- Bash tool (Git Bash, macOS, Linux): `%s <command>`" % lines["bash"])
    if "powershell" in lines:
        rows.append("- PowerShell or cmd: `%s <command>`" % lines["powershell"])
    rows += ["", "Use these lines exactly (quotes included) and give them to every agent you spawn. The code is the clone "
             "`%s`. This copy of the skill is rewritten by every setup; do not edit it." % ROOT.as_posix()]
    return "\n".join(rows)


def _rewrite_copy(stage: Path, target: Path, lines: dict) -> None:
    """Make the copied skill work without the plugin: the engine command by its full path, and the placeholders
    Claude Code fills only for plugins replaced by real paths."""
    for md in stage.rglob("*.md"):
        text = md.read_text(encoding="utf-8")
        if BLOCK_START in text and BLOCK_END in text:
            head, rest = text.split(BLOCK_START, 1)
            text = head + BLOCK_START + "\n" + _plain_block(lines) + "\n" + BLOCK_END + rest.split(BLOCK_END, 1)[1]
        text = text.replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix()).replace("${CLAUDE_SKILL_DIR}", target.as_posix())
        md.write_text(text, encoding="utf-8", newline="\n")


def step_skill(cfg: dict, force: bool) -> None:
    """Copy skill/ into Claude Code's skills folder (a copy: links need admin rights on Windows) and write this
    clone's engine command into it. Replaces only a folder it made itself (it carries ENGINE.md)."""
    target = skill_target()
    fp = skill_fingerprint()
    lines = launchers()
    if not force and (target / "SKILL.md").is_file() and _note_fingerprint(target) == fp:
        cfg["skill"] = {"dir": str(target), "fp": fp}
        say("skill: up to date (%s)" % target)
        return
    if target.exists() and not (target / ENGINE_NOTE).is_file():
        raise StepError("%s already holds a skill this setup did not install; rename or remove it (or run setup with "
                        "--no-install-skill), then run setup again" % target)
    target.parent.mkdir(parents=True, exist_ok=True)
    stage, old = target.with_name("." + target.name + ".new"), target.with_name("." + target.name + ".old")
    for d in (stage, old):                 # leftovers of an interrupted run; both names are ours
        if d.exists():
            shutil.rmtree(d)
    shutil.copytree(SKILL_SRC, stage, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    _rewrite_copy(stage, target, lines)
    note = [ENGINE_MARK, "", "# Engine of this skill", "",
            "- code (a clone of the repository): `%s`" % ROOT.as_posix(),
            "- engine command, Bash tool: `%s <command>`" % lines["bash"]]
    if "powershell" in lines:
        note.append("- engine command, PowerShell or cmd: `%s <command>`" % lines["powershell"])
    note += ["- update: `git -C \"%s\" pull --ff-only`, then `%s setup`" % (ROOT.as_posix(), lines["bash"]),
             "", "fingerprint: %s" % fp, ""]
    (stage / ENGINE_NOTE).write_text("\n".join(note), encoding="utf-8", newline="\n")
    if target.exists():
        os.replace(target, old)
    os.replace(stage, target)
    if old.exists():
        shutil.rmtree(old)
    cfg["skill"] = {"dir": str(target), "fp": fp}
    say("skill: installed for Claude Code at %s (a copy; engine command: %s)" % (target, lines["bash"]))
    legacy = target.with_name(P.LEGACY_SKILL)
    if legacy != target and (legacy / ENGINE_NOTE).is_file():
        say("NOTE: the copy installed under the product's first name is still at %s; Claude sees two skills until it is "
            "removed (ask the user first)" % legacy)


# ---------------------------------------------------------------- 1-2 Python and the venv

def _python_version(cmd: list[str]) -> tuple[tuple[int, int], str] | None:
    try:
        r = subprocess.run(cmd + ["-c", "import sys;print('%d %d' % sys.version_info[:2]);print(sys.executable)"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=child_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = r.stdout.strip().splitlines()
    if r.returncode or len(lines) < 2:
        return None
    major, minor = (int(x) for x in lines[0].split())
    return (major, minor), lines[1].strip()


def find_base_python() -> str | None:
    """A Python 3.12+ to create the venv with. 3.12 first (what the tests run on), then newer."""
    cands: list[list[str]] = []
    for v in P.PYTHON_PREFERRED:
        if WIN:
            cands.append(["py", "-" + v])
        cands.append(["python" + v])
    if shutil.which("uv"):
        for v in P.PYTHON_PREFERRED:
            r = subprocess.run(["uv", "python", "find", v], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env=child_env())
            if r.returncode == 0 and r.stdout.strip():
                cands.append([r.stdout.strip().splitlines()[-1]])
    if WIN:
        local = os.environ.get("LOCALAPPDATA", "")
        for v in P.PYTHON_PREFERRED:
            cands.append([os.path.join(local, "Programs", "Python", "Python" + v.replace(".", ""), "python.exe")])
        cands.append(["py", "-3"])
    for exe in ("/opt/homebrew/bin/python3.12", "/usr/local/bin/python3.12"):
        cands.append([exe])
    cands += [["python3"], ["python"], [sys.executable]]
    for cmd in cands:
        if os.path.isabs(cmd[0]) and not os.path.isfile(cmd[0]):
            continue
        if not os.path.isabs(cmd[0]) and not shutil.which(cmd[0]):
            continue
        got = _python_version(cmd)
        if got and got[0] >= P.PYTHON_MIN:
            return got[1]
    return None


def install_python() -> None:
    """User-level, non-interactive installs only. Raises NeedsHuman when none is possible."""
    v = "%d.%d" % P.PYTHON_MIN
    if shutil.which("uv"):
        say("installing Python %s with uv (user folder)" % v)
        if run(["uv", "python", "install", v], check=False, env=child_env()) == 0:
            return
    if WIN and shutil.which("winget"):
        say("installing Python %s with winget (for this user only)" % v)
        if run(["winget", "install", "-e", "--id", "Python.Python." + v, "--scope", "user", "--silent",
                "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"], check=False) == 0:
            return
    if MAC and shutil.which("brew"):
        say("installing Python %s with Homebrew" % v)
        if run(["brew", "install", "python@" + v], check=False) == 0:
            return
    if WIN:
        cmd = "winget install -e --id Python.Python.%s --scope user" % v
    elif MAC:
        cmd = "brew install python@%s   (Homebrew: https://brew.sh)" % v
    else:
        cmd = "sudo apt-get install -y python%s python%s-venv   (or your distribution's package manager)" % (v, v)
    raise NeedsHuman("Python %s or newer is not installed" % v, cmd)


def step_venv(cfg: dict) -> None:
    vpy = venv_python()
    if vpy.is_file():
        got = _python_version([str(vpy)])
        if got and got[0] >= P.PYTHON_MIN:
            say("environment: %s (Python %d.%d)" % (venv_dir(), *got[0]))
            return
        if (venv_dir() / "pyvenv.cfg").is_file():
            say("environment at %s is broken; making it again" % venv_dir())
            shutil.rmtree(venv_dir())
    base = find_base_python()
    if not base:
        install_python()
        base = find_base_python()
        if not base:
            raise NeedsHuman("Python %d.%d was installed but cannot be found yet" % P.PYTHON_MIN,
                             "open a new terminal, or restart Claude Code, then ask again")
    say("creating the environment with %s -> %s" % (base, venv_dir()))
    venv_dir().parent.mkdir(parents=True, exist_ok=True)
    r = run([base, "-m", "venv", venv_dir()], check=False, capture=True, env=child_env())
    if r.returncode or not vpy.is_file():
        if "ensurepip" in (r.stdout + r.stderr):
            raise NeedsHuman("this Python has no venv module", "sudo apt-get install -y python3-venv")
        raise StepError("could not create the environment: %s" % (r.stderr or r.stdout).strip()[-600:])
    run([vpy, "-m", "pip", "install", "--upgrade", "--progress-bar", "off", "pip", "setuptools>=68", "wheel"],
        env=child_env(), show=_pip_line)
    cfg["engine_fp"] = ""


# ---------------------------------------------------------------- 3 the engine

def _engine_location(cfg: dict) -> str:
    r = run([venv_python(), "-c", "import %s, os; print(os.path.dirname(%s.__file__))" % (P.PACKAGE, P.PACKAGE)],
            check=False, capture=True, env=child_env(cfg))
    return r.stdout.strip() if r.returncode == 0 else ""


def step_engine(cfg: dict, extras: list[str], force: bool) -> list[str]:
    src = ROOT / "src" / P.PACKAGE
    if not force and cfg.get("engine_fp") == engine_fingerprint(extras) and \
            os.path.normcase(os.path.realpath(_engine_location(cfg) or "-")) == os.path.normcase(os.path.realpath(src)):
        say("engine: installed from %s" % ROOT)
        return extras
    vpy = venv_python()
    env = child_env(cfg)
    if cfg.get("engine_fp"):
        say("linking the engine to this plugin folder (after an update: seconds, more if its packages changed)")
    else:
        say("installing the engine and its packages (first time: about 450 MB of downloads, a few minutes)")
    run([vpy, "-m", "pip", "install", "--upgrade", "--progress-bar", "off", "pip", "setuptools>=68", "wheel"], env=env,
        show=_pip_line)
    if "ocr" in extras and sys.platform.startswith("linux") and platform.machine().lower() in ("x86_64", "amd64"):
        # the default Linux torch wheel brings ~3 GB of CUDA; the OCR gate runs fine on the CPU build
        run([vpy, "-m", "pip", "install", "--progress-bar", "off", "torch", "torchvision", "--index-url", TORCH_CPU_INDEX],
            env=env, show=_pip_line, check=False)
    spec = "%s[%s]" % (ROOT, ",".join(extras)) if extras else str(ROOT)
    rc = run([vpy, "-m", "pip", "install", "--progress-bar", "off", "--no-build-isolation", "-e", spec], env=env,
             show=_pip_line, check=False)
    if rc and "ocr" in extras:
        say("the OCR extra did not install on this computer; continuing without it (the text gate will say SKIPPED)")
        extras = [e for e in extras if e != "ocr"]
        spec = "%s[%s]" % (ROOT, ",".join(extras)) if extras else str(ROOT)
        rc = run([vpy, "-m", "pip", "install", "--progress-bar", "off", "--no-build-isolation", "-e", spec], env=env,
                 show=_pip_line, check=False)
    if rc:
        raise StepError("pip could not install the engine (see the lines above; the full log is %s)" % _LOG[0])
    where = _engine_location(cfg)
    if os.path.normcase(os.path.realpath(where or "-")) != os.path.normcase(os.path.realpath(src)):
        raise StepError("the engine imports from %r, expected %s" % (where, src))
    cfg["engine_fp"] = engine_fingerprint(extras)
    cfg["extras"] = extras
    say("engine: installed from %s" % ROOT)
    return extras


# ---------------------------------------------------------------- 4 library

def step_library(cfg: dict) -> None:
    key = P.env("LIBRARY")
    env = cfg.setdefault("env", {})
    if P.setting("LIBRARY"):
        say("library: %s (from %s)" % (P.setting("LIBRARY"), key if os.environ.get(key) else P.legacy_env("LIBRARY")))
        return
    lib = Path(env.get(key) or P.library_default())
    lib.mkdir(parents=True, exist_ok=True)
    env[key] = str(lib)
    say("library: %s" % lib)


# ---------------------------------------------------------------- 5 FFmpeg

def _ffmpeg_candidates(cfg: dict) -> list[str]:
    out = [P.setting("FFMPEG", ""), (cfg.get("env") or {}).get(P.env("FFMPEG"), ""), shutil.which("ffmpeg") or ""]
    if WIN:
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        out.append(str(local / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"))
        out += sorted((str(p) for p in (local / "Microsoft" / "WinGet" / "Packages").glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe")),
                      reverse=True)
    else:
        out += ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"]
    return [c for c in dict.fromkeys(out) if c and os.path.isfile(c)]


def _ffmpeg_full(ffmpeg: str) -> bool:
    try:
        enc = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=60).stdout
        flt = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return re.search(r"\slibx264\s", enc) is not None and all(re.search(r"\s%s\s" % f, flt) for f in ("loudnorm", "ebur128"))


def _ffprobe_next_to(ffmpeg: str) -> str:
    p = Path(ffmpeg)
    probe = p.with_name(p.name.replace("ffmpeg", "ffprobe"))
    return str(probe) if probe.is_file() else (shutil.which("ffprobe") or "")


def _find_ffmpeg(cfg: dict) -> str:
    for c in _ffmpeg_candidates(cfg):
        if _ffmpeg_full(c) and _ffprobe_next_to(c):
            return c
    return ""


def step_ffmpeg(cfg: dict) -> None:
    ffmpeg = _find_ffmpeg(cfg)
    if not ffmpeg:
        if WIN and shutil.which("winget"):
            say("installing FFmpeg (full build) with winget, for this user only")
            for scope in (["--scope", "user"], []):
                if run(["winget", "install", "-e", "--id", "Gyan.FFmpeg", *scope, "--silent", "--accept-package-agreements",
                        "--accept-source-agreements", "--disable-interactivity"], check=False) == 0:
                    break
        elif MAC and shutil.which("brew"):
            say("installing FFmpeg with Homebrew")
            run(["brew", "install", "ffmpeg"], check=False)
        ffmpeg = _find_ffmpeg(cfg)
    if not ffmpeg:
        if WIN:
            cmd = "winget install -e --id Gyan.FFmpeg"
        elif MAC:
            cmd = "brew install ffmpeg   (Homebrew: https://brew.sh)"
        else:
            cmd = "sudo apt-get install -y ffmpeg   (or your distribution's package manager)"
        raise NeedsHuman("FFmpeg (a full build with libx264, loudnorm, ebur128) is not installed", cmd)
    env = cfg.setdefault("env", {})
    env[P.env("FFMPEG")], env[P.env("FFPROBE")] = ffmpeg, _ffprobe_next_to(ffmpeg)
    say("ffmpeg: %s" % ffmpeg)


# ---------------------------------------------------------------- 6 Node, HyperFrames, Chrome

def _node_version(node: str) -> tuple[int, ...] | None:
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=30).stdout.strip().lstrip("v")
        return tuple(int(x) for x in out.split(".")[:3])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _portable_node_dirs() -> list[Path]:
    tools = home() / "tools"
    return sorted((d for d in tools.glob("node-v*") if d.is_dir()), reverse=True) if tools.is_dir() else []


def _node_exe(d: Path) -> Path:
    return d / "node.exe" if WIN else d / "bin" / "node"


def _find_node(cfg: dict) -> str:
    cands = [P.setting("NODE", ""), (cfg.get("env") or {}).get(P.env("NODE"), ""), shutil.which("node") or ""]
    cands += [str(_node_exe(d)) for d in _portable_node_dirs()]
    for c in dict.fromkeys(cands):
        if c and os.path.isfile(c):
            v = _node_version(c)
            if v and v[:2] >= P.NODE_MIN:
                return c
    return ""


def _fetch(url: str, dest: Path | None = None) -> bytes:
    """Download with urllib; falls back to curl (some Pythons lack CA certificates). Returns the bytes when no dest."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "%s-setup" % P.PACKAGE})
        with urllib.request.urlopen(req, timeout=120) as r:
            if dest is None:
                return r.read()
            with dest.open("wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            return b""
    except Exception as exc:  # noqa: BLE001 - try curl before giving up
        if not shutil.which("curl"):
            raise StepError("download failed: %s (%s)" % (url, exc)) from exc
        if dest is None:
            return run(["curl", "-fsSL", url], capture=True).stdout.encode("utf-8")
        run(["curl", "-fsSL", "-o", dest, url], capture=True)
        return b""


def _node_release() -> str:
    try:
        for item in json.loads(_fetch("https://nodejs.org/dist/index.json").decode("utf-8")):
            v = item.get("version", "")
            if v.startswith("v22.") and item.get("lts"):
                return v
    except (StepError, ValueError):
        pass
    return NODE_FALLBACK


def install_portable_node() -> str:
    """The official Node.js archive unpacked into ~/.editclone/tools: no installer, no admin rights."""
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    plat, ext = ("win", "zip") if WIN else ("darwin", "tar.gz") if MAC else ("linux", "tar.xz")
    version = _node_release()
    name = "node-%s-%s-%s" % (version, plat, arch)
    tools = home() / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    archive = tools / ("%s.%s" % (name, ext))
    say("downloading Node.js %s (~30 MB) into %s" % (version, tools))
    sums = _fetch("https://nodejs.org/dist/%s/SHASUMS256.txt" % version).decode("utf-8")
    want = next((ln.split()[0] for ln in sums.splitlines() if ln.strip().endswith(archive.name)), "")
    _fetch("https://nodejs.org/dist/%s/%s" % (version, archive.name), archive)
    got = hashlib.sha256(archive.read_bytes()).hexdigest()
    if not want or got != want:
        archive.unlink(missing_ok=True)
        raise StepError("Node.js download checksum mismatch (%s)" % archive.name)
    if ext == "zip":
        with zipfile.ZipFile(archive) as z:
            z.extractall(tools)
    else:
        with tarfile.open(archive) as t:
            if hasattr(tarfile, "data_filter"):
                t.extractall(tools, filter="data")
            else:
                t.extractall(tools)  # noqa: S202 - official archive, checksum verified above
    archive.unlink(missing_ok=True)
    node = _node_exe(tools / name)
    if not node.is_file():
        raise StepError("Node.js archive did not contain %s" % node)
    return str(node)


def _npm_cli(node: str) -> list[str]:
    real = Path(os.path.realpath(node))
    for c in (real.parent / "node_modules" / "npm" / "bin" / "npm-cli.js",
              real.parent.parent / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js"):
        if c.is_file():
            return [node, str(c)]
    npm = shutil.which("npm")
    if npm:
        return [npm]
    raise StepError("npm was not found next to %s" % node)


def _hyperframes_works(node: str, env: dict) -> bool:
    if not hyperframes_cli().is_file() or hyperframes_installed() != hyperframes_wanted():
        return False
    r = run([node, hyperframes_cli(), "--version"], check=False, capture=True, env=env, timeout=120)
    return r.returncode == 0


def step_node(cfg: dict) -> None:
    node = _find_node(cfg)
    if not node:
        node = install_portable_node()
    cfg.setdefault("env", {})[P.env("NODE")] = node
    say("node: %s (v%s)" % (node, ".".join(map(str, _node_version(node) or ()))))
    env = child_env(cfg)
    env["PATH"] = str(Path(node).parent) + os.pathsep + env.get("PATH", "")
    if _hyperframes_works(node, env):
        say("hyperframes: %s" % hyperframes_installed())
    else:
        say("installing HyperFrames %s into the plugin folder (~110 MB)" % hyperframes_wanted())
        npm = _npm_cli(node)
        flags = ["--no-audit", "--no-fund", "--loglevel=error"]
        if run(npm + ["ci"] + flags, cwd=ROOT, env=env, check=False) != 0:
            run(npm + ["install"] + flags, cwd=ROOT, env=env)
        if not _hyperframes_works(node, env):
            raise StepError("HyperFrames did not install into %s" % (ROOT / "node_modules"))
        say("hyperframes: %s" % hyperframes_installed())
    step_chrome(node, env)


def _chrome_path(node: str, env: dict) -> str:
    r = run([node, hyperframes_cli(), "browser", "path"], check=False, capture=True, env=env, timeout=120)
    found = [ln.strip() for ln in r.stdout.splitlines() if ln.strip() and os.path.isfile(ln.strip())]
    return found[0] if r.returncode == 0 and found else ""


def step_chrome(node: str, env: dict) -> None:
    """HyperFrames' pinned chrome-headless-shell (same pixels on every computer, the fast capture path).
    `browser path` also accepts an installed desktop Chrome; that one renders too, so it is the fallback."""
    have = _chrome_path(node, env)
    if "chrome-headless-shell" in have:
        say("chrome: %s" % have)
        return
    for attempt in (1, 2, 3):
        say("downloading the headless Chrome HyperFrames renders with (~130 MB)%s" % ("" if attempt == 1 else ", try %d" % attempt))
        if run([node, hyperframes_cli(), "browser", "ensure"], env=env, check=False, show=lambda ln: "fail" in ln.lower()) == 0:
            have = _chrome_path(node, env)
            if "chrome-headless-shell" in have:
                say("chrome: %s" % have)
                return
    if have:
        say("chrome: the headless Chrome did not download; HyperFrames will use the installed Chrome (%s); renders work, "
            "slower; `editclone setup` tries the download again" % have)
        return
    raise StepError("no Chrome for HyperFrames: the download failed and no installed Chrome was found (network?); run setup again")


# ---------------------------------------------------------------- 7-9 models and the speech device

def _venv_script(cfg: dict, code: str, *, extra: dict | None = None, check: bool = True, capture: bool = False,
                 timeout: float | None = None):
    return run([venv_python(), "-c", code], env=child_env(cfg, extra), check=check, capture=capture, timeout=timeout)


SPEECH_CODE = r"""
import sys
from editclone.voice import transcribe as t
ok, where = t.model_ready()
if not ok:
    from faster_whisper.utils import download_model
    download_model(t.model_name())
    ok, where = t.model_ready()
print(("READY " if ok else "MISSING ") + t.model_name() + " " + where)
sys.exit(0 if ok else 1)
"""


def step_speech(cfg: dict) -> None:
    r = _venv_script(cfg, "from editclone.voice import transcribe as t; ok, w = t.model_ready(); print(int(ok), t.model_name(), w)",
                     capture=True)
    if r.stdout.startswith("1"):
        say("speech model: present (%s)" % r.stdout.split(" ", 1)[1].strip())
        return
    free = shutil.disk_usage(home()).free / 1e9
    if free < 2.5:
        raise StepError("the speech model needs ~1.6 GB and only %.1f GB is free; free some disk space and run setup again" % free)
    say("downloading the speech model (faster-whisper large-v3-turbo, ~1.6 GB; once)")
    _venv_script(cfg, SPEECH_CODE)


GPU_CODE = r"""
import os, sys
import ctranslate2
n = ctranslate2.get_cuda_device_count()
print("DEVICES", n, ctranslate2.__version__)
if n:
    from editclone.voice.transcribe import Speech
    s = Speech(lang="en")
    s.model()
    print("DEVICE", s.device)
"""


def step_gpu(cfg: dict, allow_cuda_libs: bool, force: bool) -> None:
    key = P.env("WHISPER_DEVICE")
    env = cfg.setdefault("env", {})
    r = _venv_script(cfg, "import ctranslate2; print(ctranslate2.get_cuda_device_count(), ctranslate2.__version__)", capture=True,
                     check=False)
    sig = "%s|%s" % (r.stdout.strip(), P.setting("WHISPER_MODEL", ""))
    if not force and (cfg.get("gpu") or {}).get("sig") == sig:
        say("speech device: %s" % cfg["gpu"]["device"])
        return
    devices = int((r.stdout.split() or ["0"])[0]) if r.returncode == 0 else 0
    device = "cpu"
    retry_later = False   # a decision forced by a network error or a full disk is not remembered
    if devices:
        test = _venv_script(cfg, GPU_CODE, extra={key: "cuda"}, check=False, capture=True, timeout=900)
        if test.returncode != 0 and allow_cuda_libs and not MAC:
            free = shutil.disk_usage(home()).free / 1e9
            if free < 5:
                say("a GPU is here but its CUDA libraries are missing, and only %.1f GB is free (they need ~2.5 GB while "
                    "installing): skipping them; free some space and run setup again to use the GPU" % free)
                retry_later = True
            else:
                say("a GPU is here but its CUDA libraries are missing: installing cuBLAS and cuDNN into the environment (~1.1 GB)")
                if run([venv_python(), "-m", "pip", "install", "--progress-bar", "off", "--no-cache-dir", "nvidia-cublas-cu12",
                        "nvidia-cudnn-cu12>=9,<10"], env=child_env(cfg), show=_pip_line, check=False) != 0:
                    say("the CUDA libraries did not download (network?); run setup again to retry")
                    retry_later = True
                test = _venv_script(cfg, GPU_CODE, extra={key: "cuda"}, check=False, capture=True, timeout=900)
        if test.returncode == 0 and "DEVICE cuda" in test.stdout:
            device = "cuda"
        else:
            say("the GPU did not transcribe a test second (%s): speech runs on the CPU, slower but the same words"
                % ((test.stderr or test.stdout).strip().splitlines() or ["?"])[-1][:160])
    if device == "cuda":
        env.pop(key, None)          # the engine's default 'auto' tries the GPU first
    else:
        env[key] = "cpu"            # skip a GPU attempt that is known to fail
    cfg["gpu"] = {"sig": "" if retry_later else sig, "device": device}
    say("speech device: %s" % device)


OCR_CODE = r"""
import sys
from editclone.gates import text
d = text.model_dir()
d.mkdir(parents=True, exist_ok=True)
import easyocr
for langs in (["en"], ["tr", "en"]):
    easyocr.Reader(langs, gpu=False, model_storage_directory=str(d), download_enabled=True, verbose=False)
print("READY", d)
"""


def step_ocr(cfg: dict, extras: list[str]) -> None:
    if "ocr" not in extras:
        say("ocr: not installed (the text gate will say SKIPPED)")
        return
    r = _venv_script(cfg, "from editclone.gates import text; print(text.model_dir())", capture=True)
    d = Path(r.stdout.strip())
    if all((d / f).is_file() for f in OCR_FILES):
        say("ocr weights: %s" % d)
        return
    say("downloading the OCR weights for the text gate (~100 MB)")
    if _venv_script(cfg, OCR_CODE, check=False) != 0:
        say("ocr weights could not be downloaded; the text gate will say SKIPPED until they are")


def _matte_manifest() -> dict:
    return json.loads((ROOT / "models" / "matte-manifest.json").read_text(encoding="utf-8"))


def _valid_pinned_file(path: Path, info: dict) -> bool:
    return (path.is_file() and path.stat().st_size == int(info["bytes"])
            and hashlib.sha256(path.read_bytes()).hexdigest() == info["sha256"])


def _download_pinned(path: Path, info: dict) -> None:
    """Download to a private temp name, publish only after exact byte length and SHA-256 match the manifest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".part-%d" % os.getpid())
    temp.unlink(missing_ok=True)
    try:
        _fetch(info["url"], temp)   # urllib, curl when the Python lacks CA certificates
        if not _valid_pinned_file(temp, info):
            raise StepError("downloaded matte model failed size/SHA-256 verification: %s" % path.name)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def step_matte(cfg: dict, selection: str, extras: list[str]) -> None:
    if selection == "none" or "matte" not in extras:
        say("person matting: not installed (apply uses the plain-card fallback)")
        return
    models = _matte_manifest()["models"]
    wanted = ("modnet", "mediapipe") if selection == "auto" else (selection,)
    folder = home() / "models" / "matte"
    cfg.setdefault("env", {})[P.env("MATTE_MODELS")] = str(folder)
    folder.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(folder).free
    need = sum(int(models[name]["bytes"]) for name in wanted)
    if free < need + 50_000_000:
        say("person matting skipped: the models need %.1f MB plus working room and only %.1f MB is free; "
            "apply uses the plain-card fallback until `editclone setup --matte auto` runs again" % (need / 1e6, free / 1e6))
        return
    for name in wanted:
        info = models[name]
        target = folder / info["file"]
        if _valid_pinned_file(target, info):
            say("person matting %s: present (%.1f MB)" % (name, target.stat().st_size / 1e6))
            continue
        say("downloading person matting %s (%.1f MB, SHA-256 pinned)" % (name, int(info["bytes"]) / 1e6))
        try:
            _download_pinned(target, info)
        except (OSError, StepError) as exc:  # optional: a failed download never stops the rest of setup
            say("person matting %s could not be downloaded (%s); apply falls back to the next backend or a plain card"
                % (name, str(exc).splitlines()[0] if str(exc) else type(exc).__name__))
    shutil.copy2(ROOT / "models" / "MATTE_NOTICE.txt", folder / "NOTICE.txt")
    say("person matting NOTICE: %s" % (folder / "NOTICE.txt"))


# ---------------------------------------------------------------- lock

def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if WIN:
        import ctypes
        k = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def acquire_lock() -> Path:
    home().mkdir(parents=True, exist_ok=True)
    lock = home() / "setup.lock"
    told = False
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return lock
        except FileExistsError:
            try:
                pid = int(lock.read_text().strip() or "0")
                age = time.time() - lock.stat().st_mtime
            except (OSError, ValueError):
                pid, age = 0, 0.0
            if not _pid_alive(pid) or age > 6 * 3600:
                lock.unlink(missing_ok=True)
                continue
            if not told:
                say("another setup is running (process %d); waiting for it to finish" % pid)
                told = True
            time.sleep(5)


# ---------------------------------------------------------------- main

def where(cfg: dict) -> dict:
    return {"plugin_root": str(ROOT), "mode": "plugin" if running_as_plugin() else "clone",
            "engine_command": launchers(), "skill": (cfg.get("skill") or {}).get("dir", ""),
            "home": str(home()), "venv_python": str(venv_python()), "config": str(config_path()),
            "log": str(home() / "setup.log"), "installed": is_installed(cfg),
            "doctor_ready": bool(cfg.get("ready")), "env": cfg.get("env", {})}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="%s setup" % P.PACKAGE, description="Set up the engine on this computer (idempotent).")
    ap.add_argument("--check", action="store_true", help="only say whether the setup is current (exit 0) or not (exit 1)")
    ap.add_argument("--force", action="store_true", help="re-check every step instead of trusting the saved state")
    ap.add_argument("--no-ocr", action="store_true", help="skip the OCR extra (PyTorch, large); the text gate then says SKIPPED")
    ap.add_argument("--no-speech", action="store_true", help="do not download the speech model now")
    ap.add_argument("--no-cuda-libs", action="store_true", help="never install the CUDA libraries; use the CPU when they are missing")
    ap.add_argument("--matte", choices=["auto", "modnet", "mediapipe", "none"], default="auto",
                    help="person-matting models to prepare (default: MODNet plus MediaPipe fallback)")
    ap.add_argument("--dev", action="store_true", help="also install the test tools (pytest)")
    sk = ap.add_mutually_exclusive_group()
    sk.add_argument("--install-skill", dest="install_skill", action="store_true", default=None,
                    help="copy the skill into Claude Code's skills folder (default for a plain clone, not for a plugin)")
    sk.add_argument("--no-install-skill", dest="install_skill", action="store_false", help="never copy the skill")
    args = ap.parse_args(argv)
    cfg = load_config()
    if args.check:
        info = where(cfg)
        print(json.dumps(info, ensure_ascii=False, indent=1))
        return 0 if info["installed"] and info["doctor_ready"] else 1

    started = time.time()
    lock = acquire_lock()
    _LOG[:] = [home() / "setup.log"]
    _log("\n===== %s setup %s, plugin %s" % (P.PACKAGE, time.strftime("%Y-%m-%d %H:%M:%S"), ROOT))
    humans: list[NeedsHuman] = []
    try:
        cfg = load_config()  # again: a setup we waited for may have finished meanwhile
        if home().name == P.LEGACY_HOME_DIR:
            say("environment: %s (made under the product's first name; kept and used as it is)" % home())
        if not args.force and is_installed(cfg) and not args.dev:
            say("already set up (%s); checking with doctor" % home())
        extras = [e for e in cfg.get("extras", list(EXTRAS_DEFAULT)) if not (args.no_ocr and e == "ocr")]
        if args.matte == "none":
            extras = [e for e in extras if e != "matte"]
        elif "matte" not in extras:
            extras.append("matte")
        if not args.no_ocr and "ocr" not in extras and not cfg.get("extras_tried_ocr"):
            extras.append("ocr")
        if args.dev and "dev" not in extras:
            extras.append("dev")
        free = shutil.disk_usage(home()).free / 1e9
        if free < 6 and not cfg.get("engine_fp"):
            say("warning: only %.1f GB free at %s; the first setup needs about 4-5 GB" % (free, home()))
        cfg["ready"] = False
        if args.install_skill is not None:
            cfg["install_skill"] = args.install_skill      # remembered for the launcher's automatic re-runs
        install_skill = cfg.get("install_skill")
        if install_skill is None:
            install_skill = not running_as_plugin()
        if install_skill:          # first: a file copy, so the skill is there even if a long download fails later
            step_skill(cfg, args.force)
        else:
            cfg.pop("skill", None)
        save_config(cfg)
        step_venv(cfg)
        extras = step_engine(cfg, extras, args.force)
        if "ocr" not in extras:
            cfg["extras_tried_ocr"] = True
        save_config(cfg)
        step_library(cfg)
        cfg["root"] = str(ROOT)
        for step in (step_ffmpeg, step_node):
            try:
                step(cfg)
            except NeedsHuman as exc:
                humans.append(exc)
            save_config(cfg)
        if not args.no_speech:
            step_speech(cfg)
            step_gpu(cfg, allow_cuda_libs=not args.no_cuda_libs, force=args.force)
            save_config(cfg)
        step_matte(cfg, args.matte, extras)
        save_config(cfg)
        step_ocr(cfg, extras)
        cfg["root"] = str(ROOT)
        say("checking everything with doctor")
        rc = run([venv_python(), "-m", P.PACKAGE, "doctor"], env=child_env(cfg), check=False)
        cfg["ready"] = rc == 0 and not humans
        cfg["setup_version"] = SETUP_VERSION
        save_config(cfg)
    except NeedsHuman as exc:
        humans.append(exc)
        save_config(cfg)
    except StepError as exc:
        save_config(cfg)
        say("FAILED: %s" % exc)
        say("full log: %s" % (home() / "setup.log"))
        print("SETUP: FAILED")
        return 3
    finally:
        lock.unlink(missing_ok=True)
    took = time.time() - started
    if cfg.get("skill"):
        lines = launchers()
        say("skill: %s; engine command: %s%s" % (cfg["skill"]["dir"], lines["bash"],
                                                 " (PowerShell: %s)" % lines["powershell"] if "powershell" in lines else ""))
    if humans:
        for h in humans:
            say("missing: %s" % h.what)
        print("ASK THE USER TO RUN (one time, then ask again):")
        for h in humans:
            print("  " + h.command)
        print("SETUP: NEEDS THE USER (%.0f s)" % took)
        return 2
    if cfg["ready"]:
        print("SETUP: READY (%.0f s)  environment %s" % (took, home()))
        return 0
    print("SETUP: NOT READY (%.0f s): see the MISSING lines above; full log %s" % (took, home() / "setup.log"))
    return 1


if __name__ == "__main__":
    sys.exit(main())

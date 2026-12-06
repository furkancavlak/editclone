"""The launcher behind bin/editclone and bin/editclone.cmd: every engine command goes through here, on every OS.

    editclone setup [...]     set up this computer (scripts/bootstrap.py); safe to run again
    editclone where           where the environment, config, library and log are; is the setup current?
    editclone python FILE ... the engine's Python with the engine's settings (for agents' scripts)
    editclone hyperframes ... the plugin's pinned HyperFrames CLI (render, lint, ...)
    editclone <command> ...   the engine (`editclone doctor`, `editclone prepare ...`, ...)

Before an engine command it checks, cheaply, that the setup matches this folder (plugin or plain clone). After a
plugin update (new folder) or a `git pull` that changed the skill or the packages it re-runs the setup, which then
only re-links the engine and HyperFrames and copies the skill again (seconds to a minute).
On a computer that was never set up it does not start a long install inside a command: it exits 3 and says
to run `editclone setup` first.

Runs under any Python 3.10+; when that is not the environment's Python it hands over to it.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bootstrap as B  # noqa: E402
import product as P  # noqa: E402

NOT_SET_UP = 3


def _in_venv() -> bool:
    try:
        return Path(sys.prefix).resolve() == B.venv_dir().resolve()
    except OSError:
        return False


def _engine(argv: list[str]) -> int:
    cfg = B.load_config()
    P.adopt_legacy_settings(os.environ)   # settings under the first name (EDITMETRY_*) still count
    for k, v in (cfg.get("env") or {}).items():
        os.environ.setdefault(k, v)      # what the user set themselves always wins
    for k in ("PYTHONUTF8", "PYTHONIOENCODING"):
        os.environ.setdefault(k, "utf-8" if k == "PYTHONIOENCODING" else "1")
    node = os.environ.get(P.env("NODE"))
    if node:                             # HyperFrames starts `node`/`npx` by name in places
        os.environ["PATH"] = str(Path(node).parent) + os.pathsep + os.environ.get("PATH", "")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass
    os.environ.setdefault(P.env("REPO"), str(B.ROOT))   # recipes find elements/, overlay/ and node_modules here
    os.environ.setdefault(P.legacy_env("REPO"), os.environ[P.env("REPO")])   # recipes written under the first name
    if argv[:1] == ["python"]:          # the engine's own Python, for agents' scripts (recipes, sheets)
        return subprocess.call([sys.executable] + argv[1:])
    if argv[:1] == ["hyperframes"]:     # the pinned HyperFrames CLI of this plugin
        return subprocess.call([os.environ.get(P.env("NODE")) or "node", str(B.hyperframes_cli())] + argv[1:])
    sys.path.insert(0, str(B.ROOT / "src"))
    from importlib import import_module

    cli = import_module(P.PACKAGE + ".cli")
    return int(cli.main(argv) or 0)


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "setup":
        return B.main(argv[1:])
    if cmd == "where":
        return B.main(["--check"])
    if not B.venv_python().is_file():
        print("%s is not set up on this computer yet. Run `%s setup` first (one time; it downloads about 2.5 GB and "
              "takes 15-45 minutes; run it in the background)." % (P.DISPLAY, P.PACKAGE), file=sys.stderr)
        return NOT_SET_UP
    if not B.is_installed():
        print("[%s] the code changed since the last setup (plugin update or git pull); updating first" % P.PACKAGE,
              file=sys.stderr)
        rc = B.main([]) if _in_venv() else subprocess.call([str(B.venv_python()), str(HERE / "bootstrap.py")],
                                                           env=B.child_env())
        if rc not in (0,):
            print("[%s] setup did not finish (exit %d); run `%s setup` and read its last lines" % (P.PACKAGE, rc, P.PACKAGE),
                  file=sys.stderr)
            return rc
    if not _in_venv():
        return subprocess.call([str(B.venv_python()), str(Path(__file__).resolve())] + argv, env=B.child_env())
    return _engine(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""The product's name in one place for the setup scripts (bootstrap.py, launch.py).

docs/RENAME.md lists every other place that carries it. The product was first called Editmetry: settings,
the per-user folder and the library folder of that name are still read (LEGACY_*), never moved or deleted.
Standard library only: this file is imported by a system Python before the engine's environment exists.
"""
from __future__ import annotations

import os
from pathlib import Path

DISPLAY = "EditClone"            # what the user reads
PACKAGE = "editclone"            # Python package (src/<PACKAGE>) and the engine's module name
ENV = "EDITCLONE"                # prefix of every setting: EDITCLONE_HOME, EDITCLONE_LIBRARY, ...
HOME_DIR = ".editclone"          # per-user folder: venv, portable tools, config, setup log
LIBRARY_DIR = "editclone-library"  # default library folder in the user's home
LEGACY_ENV = "EDITMETRY"         # the first name's settings: read when the new one is not set
LEGACY_HOME_DIR = ".editmetry"   # used when it exists and HOME_DIR does not
LEGACY_LIBRARY_DIR = "editmetry-library"  # same rule for the default library
LEGACY_SKILL = "editmetry"       # skill folder name of a plain install made under the first name
PYTHON_MIN = (3, 12)             # the engine's requires-python (pyproject.toml)
PYTHON_PREFERRED = ("3.12", "3.13", "3.14")  # tried in this order; 3.12 is what the tests run on
NODE_MIN = (22, 19)              # HyperFrames' minimum (package.json engines)


def env(name: str) -> str:
    """Full name of a setting: env('HOME') -> 'EDITCLONE_HOME'."""
    return "%s_%s" % (ENV, name)


def legacy_env(name: str) -> str:
    """The same setting under the first name: legacy_env('HOME') -> 'EDITMETRY_HOME'."""
    return "%s_%s" % (LEGACY_ENV, name)


def setting(name: str, default: str | None = None) -> str | None:
    """A setting from the environment: the new name, else the first name, else `default`."""
    return os.environ.get(env(name)) or os.environ.get(legacy_env(name)) or default


def adopt_legacy_settings(values: dict) -> dict:
    """Copy every EDITMETRY_<X> in `values` to EDITCLONE_<X> where that is missing (old keys stay). Used on
    os.environ and on the config's "env" written by a setup made under the first name."""
    for k, v in list(values.items()):
        if k.startswith(LEGACY_ENV + "_"):
            values.setdefault(ENV + k[len(LEGACY_ENV):], v)
    return values


def _new_or_legacy(new: Path, legacy: Path) -> Path:
    return legacy if not new.exists() and legacy.exists() else new


def home() -> Path:
    """Per-user data folder. Survives plugin updates (the plugin folder itself changes on every update).
    A folder made under the first name (~/.editmetry) is used while ~/.editclone does not exist."""
    override = setting("HOME")
    if override:
        return Path(override).expanduser()
    return _new_or_legacy(Path.home() / HOME_DIR, Path.home() / LEGACY_HOME_DIR)


def library_default() -> Path:
    return _new_or_legacy(Path.home() / LIBRARY_DIR, Path.home() / LEGACY_LIBRARY_DIR)

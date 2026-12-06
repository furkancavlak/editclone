"""The product's name in one place for the setup scripts (bootstrap.py, launch.py).

The name is temporary. docs/RENAME.md lists every other place that carries it.
Standard library only: this file is imported by a system Python before the engine's environment exists.
"""
from __future__ import annotations

import os
from pathlib import Path

DISPLAY = "Editmetry"            # what the user reads
PACKAGE = "editmetry"            # Python package (src/<PACKAGE>) and the engine's module name
ENV = "EDITMETRY"                # prefix of every setting: EDITMETRY_HOME, EDITMETRY_LIBRARY, ...
HOME_DIR = ".editmetry"          # per-user folder: venv, portable tools, config, setup log
LIBRARY_DIR = "editmetry-library"  # default library folder in the user's home
PYTHON_MIN = (3, 12)             # the engine's requires-python (pyproject.toml)
PYTHON_PREFERRED = ("3.12", "3.13", "3.14")  # tried in this order; 3.12 is what the tests run on
NODE_MIN = (22, 19)              # HyperFrames' minimum (package.json engines)


def env(name: str) -> str:
    """Full name of a setting: env('HOME') -> 'EDITMETRY_HOME'."""
    return "%s_%s" % (ENV, name)


def home() -> Path:
    """Per-user data folder. Survives plugin updates (the plugin folder itself changes on every update)."""
    override = os.environ.get(env("HOME"))
    return Path(override).expanduser() if override else Path.home() / HOME_DIR


def library_default() -> Path:
    return Path.home() / LIBRARY_DIR

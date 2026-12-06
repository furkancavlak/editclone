"""Where things live. Paths may contain spaces and non-ASCII letters everywhere."""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

SETTING_PREFIX = "EDITCLONE_"
LEGACY_SETTING_PREFIX = "EDITMETRY_"   # the product's first name: still read when the new name is not set


def setting(name: str, default: str | None = None) -> str | None:
    """A setting from the environment: EDITCLONE_<name>, else EDITMETRY_<name>, else `default`."""
    return os.environ.get(SETTING_PREFIX + name) or os.environ.get(LEGACY_SETTING_PREFIX + name) or default


def repo_root() -> Path:
    """Folder that holds overlay/, schemas/, elements/ and node_modules (source checkout layout)."""
    return Path(__file__).resolve().parents[2]


def schemas_dir() -> Path:
    return repo_root() / "schemas"


def elements_dir() -> Path:
    return repo_root() / "elements"


def overlay_dir() -> Path:
    return repo_root() / "overlay"


def ensure_dir(p: str | os.PathLike) -> Path:
    d = Path(p)
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    """Reusable intermediate files. EDITCLONE_CACHE overrides; default is a per-user folder outside the repository."""
    override = setting("CACHE")
    if override:
        return ensure_dir(override)
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return ensure_dir(Path(base) / "editclone" / "cache")


def safe_stem(path: str | os.PathLike, limit: int = 40) -> str:
    """ASCII, lower-case, dash-separated name for temp and cache files ('Ham Kayıt İŞ.mp4' -> 'ham-kayit-is')."""
    stem = Path(path).stem.replace("ı", "i").replace("İ", "I")
    ascii_ = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-")
    return (slug or "file")[:limit].strip("-") or "file"

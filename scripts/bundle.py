#!/usr/bin/env python3
"""Pack the repository into one file that another computer can clone, with a default branch checked out.

    python scripts/bundle.py OUT.bundle [--branch main] [--also BRANCH ...]

`git bundle create FILE main` stores the branch but no HEAD, and `git clone FILE folder` of such a bundle leaves an
empty folder (nothing checked out). This script always writes HEAD at --branch's commit, then proves the result: it
clones the bundle twice into a temporary folder (with --branch and plain) and checks that files are checked out.
Last line: `BUNDLE: OK <file>` (exit 0) or `BUNDLE: FAILED <why>` (exit 1).

On the other computer: `git clone --branch main FILE <folder>` (the --branch is belt and braces; INSTALL.md says the
same). Standard library only; runs on Python 3.10+.
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str, cwd: Path = ROOT, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), (r.stderr or r.stdout).strip()[-600:]))
    return r


def _rmtree(path: Path) -> None:
    def again(func, p, _exc):            # git writes read-only object files; Windows refuses to delete them
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=again)
    else:
        shutil.rmtree(path, onerror=again)


def _current_branch(cwd: Path) -> str:
    r = git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=cwd, check=False)
    return r.stdout.strip() if r.returncode == 0 else ""


def make(out: Path, branch: str, also: list[str]) -> None:
    refs = [branch] + [b for b in also if b != branch]
    for b in refs:
        git("rev-parse", "--verify", "--quiet", "refs/heads/%s" % b)
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if _current_branch(ROOT) == branch:
        git("bundle", "create", str(out), "HEAD", *refs)
        return
    # HEAD of this checkout is another branch: make the bundle from a worktree with no files whose HEAD is `branch`
    tmp = Path(tempfile.mkdtemp(prefix="bundle-head-"))
    wt = tmp / "wt"
    try:
        git("worktree", "add", "--no-checkout", "--force", str(wt), branch)
        git("bundle", "create", str(out), "HEAD", *refs, cwd=wt)
    finally:
        git("worktree", "remove", "--force", str(wt), check=False)
        git("worktree", "prune", check=False)
        if tmp.exists():
            _rmtree(tmp)


def prove(bundle: Path, branch: str) -> tuple[str, str]:
    """(problem, note). problem is '' when both `git clone --branch <branch>` and a plain `git clone` of the bundle
    check out files. A bundle cannot say which branch HEAD names, only its commit: when another branch is at the same
    commit a plain clone may check that one out (same files); the note says so."""
    heads = [ln.split() for ln in git("bundle", "list-heads", str(bundle)).stdout.splitlines() if ln.strip()]
    head = next((h[0] for h in heads if h[-1] == "HEAD"), "")
    if not head:
        return "the bundle has no HEAD (a plain clone would be empty)", ""
    tmp = Path(tempfile.mkdtemp(prefix="bundle-proof-"))
    try:
        got = {}
        for name, extra in (("named", ["--branch", branch]), ("plain", [])):
            dest = tmp / name
            r = git("clone", "--quiet", *extra, str(bundle), str(dest), cwd=tmp, check=False)
            if r.returncode:
                return "git clone %s failed: %s" % (" ".join(extra), (r.stderr or r.stdout).strip()[-300:]), ""
            if not git("ls-files", cwd=dest).stdout.strip():
                return "a %s clone has no files" % name, ""
            got[name] = _current_branch(dest)
        if got["named"] != branch:
            return "git clone --branch %s checked out %r" % (branch, got["named"]), ""
        note = ""
        if got["plain"] != branch:
            note = "a plain clone checks out %r (same commit as %s); clone with --branch %s" % (got["plain"], branch, branch)
        return "", note
    finally:
        _rmtree(tmp)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Make a git bundle with a default branch, and prove it clones.")
    ap.add_argument("out", type=Path, help="the bundle file to write")
    ap.add_argument("--branch", default="main", help="the branch a clone checks out (default: main)")
    ap.add_argument("--also", nargs="*", default=[], help="more branches to carry in the same file")
    args = ap.parse_args(argv)
    note = ""
    try:
        make(args.out, args.branch, args.also)
        why, note = prove(args.out.resolve(), args.branch)
    except RuntimeError as exc:
        why = str(exc)
    if note:
        print("NOTE: " + note)
    if why:
        print("BUNDLE: FAILED %s" % why)
        return 1
    print("BUNDLE: OK %s (clone: git clone --branch %s \"%s\" <folder>)" % (args.out.resolve(), args.branch, args.out.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())

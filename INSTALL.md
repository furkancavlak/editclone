# Installing EditClone (written for Claude)

The user said something like "install https://github.com/furkancavlak/editclone" / "bunu kur: ...", or gave a local folder or a `.bundle` file instead of the URL. You do every step; the user never opens a terminal. This works the same in Claude Code in a terminal, in the VS Code extension and in the desktop app: all of them read skills from `~/.claude/skills/`. (The `/plugin` command is the other way to install; it is not available everywhere, so this file does not use it.)

Commands below are for the Bash tool (Git Bash on Windows). Inside quotes write `$HOME`, not `~`.

## 1. Already installed?

- If `~/.claude/skills/editclone/ENGINE.md` exists, it is a plain install: go to **Update** below.
- If the skill is installed as a plugin (its name shows as `editclone:editclone`, or `claude plugin list` lists `editclone@editclone`), stop: it is installed. Do not install it a second way; for an update see the plugin line under **Update**.

## 2. Get the code

The code lives in one folder per user that stays: `$HOME/editclone` (on Windows `C:\Users\<name>\editclone`). Not Downloads, not a temporary folder: the skill calls the engine there. Use another folder only when the user names one.

- `git --version` fails: git is missing. Windows: `winget install -e --id Git.Git` · macOS: `xcode-select --install` · Linux: `sudo apt-get install -y git`. Ask the user to run it (or offer to run it yourself), then continue.
- `$HOME/editclone` does not exist: `git clone --branch main "<source>" "$HOME/editclone"`, where `<source>` is exactly what the user gave: the URL, a local folder or a `.bundle` file. Keep `--branch main` (a folder or bundle can otherwise clone an empty folder or another branch). Use another branch only when the user names one.
- It exists and is a clone of the same source (`git -C "$HOME/editclone" remote get-url origin`): it is an update, go to **Update**.
- It exists and is something else: ask the user; never delete or overwrite it.
- The clone fails ("Repository not found", a login prompt or any other error). Never ask for a GitHub login first. One check works for every source type, run from any folder: `git ls-remote "<source>"` (a URL, a local folder or a `.bundle` file; it rejects a subfolder of a repository and a broken bundle). Then:
  - A URL: `https://github.com/furkancavlak/editclone` is public and cloning it needs no GitHub login, so do not assume the repository is private. Check, in this order: (1) the URL is exactly what the user gave, with no typo or extra path (`.git` at the end is optional); (2) `git ls-remote "<source>"` works without signing in for a public repository; (3) git's own error message: `Could not resolve host`, `Failed to connect`, timeouts, proxy or SSL errors are a network problem, not an access problem. Fix what these show and clone again. GitHub answers "Repository not found" both for a missing repository and for a private one you cannot see, so a failed `git ls-remote` alone does not prove the source is private. Ask the user to sign in once (`gh auth login`, or Git Credential Manager's window) only when the source is known to be private (for example the user says it is their own private fork), then clone again.
  - A local folder or a `.bundle` file: no login is involved. Check that the path exists and read git's error message from `git ls-remote "<source>"`.

Check: `git -C "$HOME/editclone" log --oneline -1` prints a commit and `$HOME/editclone/README.md` exists. An empty folder: `git -C "$HOME/editclone" checkout main`.

## 3. Set it up (in the background)

1. Free disk: under about 6 GB free, tell the user (the setup stops with a clear message when space runs out).
2. Tell the user in one line: "Setting up EditClone on this computer, once: about 2.5 GB of downloads (speech model, Python packages, a headless Chrome; plus ~1.1 GB of GPU libraries when an NVIDIA GPU is present) and 4-5 GB of disk; 15-45 minutes depending on the connection."
3. Run with the Bash tool and `run_in_background` (it outlives the 10-minute limit of a foreground command):

   `sh "$HOME/editclone/bin/editclone" setup`

   (PowerShell instead: `& "$HOME\editclone\bin\editclone.cmd" setup`. Both run `scripts/bootstrap.py`; with no Python on the computer the launcher prints the one command the user has to run.)

What it does, first thing: copies `skill/` to `~/.claude/skills/editclone/` (a copy, never a link) and writes this clone's engine command by its full path into the copy (`ENGINE.md` and the marked block in its `SKILL.md`), so the skill works with nothing on the PATH. Then: a Python environment with the engine in `~/.editclone/`, FFmpeg, Node.js, HyperFrames, the speech model, OCR weights, pinned person-matting models (about 26.2 MB plus their NOTICE), the library folder `~/editclone-library`, and a final `doctor`. Every step is skipped when already done; running it again is always safe.

## 4. Read its last line

- `SETUP: READY` -> installed.
- `SETUP: NEEDS THE USER` -> a system tool needs the user (admin rights, a prompt). Show the exact command under `ASK THE USER TO RUN`, ask them to run it once (or offer to run it yourself if they agree), then run the setup again.
- `SETUP: FAILED` or `SETUP: NOT READY` -> read the lines above it and the log it names; fix what is fixable (disk space; a network error: run it again) and tell the user plainly what is missing.

## 5. Tell the user

It is installed. From now on they just talk: "learn this editor from these finished videos: ...", "edit my raw recording with <editor name>". Claude Code reads a new skill in a new conversation; if the `editclone` skill is not listed in this one yet, read `~/.claude/skills/editclone/SKILL.md` and follow it, or suggest a new conversation.

## Update ("update EditClone", "EditClone'u güncelle")

- Plain install: `git -C "$HOME/editclone" pull --ff-only`, then `sh "$HOME/editclone/bin/editclone" setup` in the background (seconds to a minute when no packages changed). It copies the new skill over the installed one. Even without that, the next engine command notices a changed skill and runs the setup itself.
- Plugin install: `/plugin update editclone@editclone` (or `claude plugin update editclone@editclone` in a terminal).

## Remove (only when the user asks)

List the folders with their sizes and wait for the user's yes before deleting anything: the code `~/editclone`, the skill `~/.claude/skills/editclone`, the environment `~/.editclone`. The library `~/editclone-library` is the user's own work: keep it unless they name it.

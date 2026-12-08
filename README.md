# EditClone

**Install: tell Claude** (Claude Code in a terminal, in VS Code or in the desktop app):

```
install https://github.com/furkancavlak/editclone
```

Claude clones it and sets everything up by itself; you never open a terminal. (Claude: follow [INSTALL.md](INSTALL.md).)

Show Claude a finished video. It watches every frame, works out how the editor edits, re-draws the editor's effects in its own code, and applies them to your own recording.

editclone is a Claude Code skill plus a small engine that sets itself up. The intelligence is in the models you run inside Claude Code; the engine prepares what they look at, checks what they write and renders the result. The engine never calls a model.

## Status (December 2026)

Early, but the whole loop has run once on real footage:

- A 29-second vertical reel (874 frames) by one editor was watched frame by frame by four watcher agents (85 events written down, every one with the frames that prove it).
- Five effects were taken apart and re-drawn in our own code (a warm light leak at every block change, a settle-out zoom on every talking-head entry and its mirror push-in, two-size captions, a list page with the speaker in a card, a path-metaphor page). The owner compared each one side by side with the original and accepted it.
- `editclone apply` then rebuilt the reel from the owner's raw recording with only those five effects. The result is frame-identical to the hand-built composition it replaced.

Since then the planner brief holds no editor's taste: every taste choice is read from the chosen editor's profile (`editclone brief --editor ID`), and the owner picks the editor for each video. That separation is tested with a synthetic opposite editor (black and white, hard cuts); a second real editor has not been learned yet.

That is one editor and one video. Every rule learned so far is a `candidate` or an `observation`, not a confirmed habit.

## What works today

| Step | Command | What it does |
|---|---|---|
| Prepare | `editclone prepare <video> --out WORK` | every frame as labelled strips, difference strips, an overview, chunks for watchers; words with times |
| Survey | `editclone prepare VIDEO --out WORK --watch-mode survey` | 192 px survey of every frame, targeted native close-ups and two-pass collation. Trusted image-tool responses are required to certify presentation. |
| Look closer | `editclone frames WORK --range A-B [--roi]` | full-size frames of a range |
| Collate | `editclone collate WORK` | merges the watchers' notes into one timeline and cross-checks it against measured cuts, motion and text |
| Verify | `editclone verify <file or record>` | checks anything an agent wrote |
| Library | `editclone library list / check / export` | the Editors and Effects shelves; `check` with no folder checks the whole library; `export` copies a record without the reference's pixels |
| Apply | `editclone apply apply-plan.json --out OUT` | cuts the recording by a time map, places learned effects on frames or words, applies the owner's preferences, renders `final.mp4` and a per-frame log |
| Compare | `editclone sbs A B --out FILE [--diff]` | side by side with labels and frame numbers, optional difference panel |
| Voice | `editclone voice prepare <recording> --out DIR` · `voice manual DIR` · `voice apply DIR` | the recording's words chunk by chunk (every take), retakes and hidden restarts found and reviewed, a repeat gate on the cut voice, a listening page, then the kept ranges for `apply` |
| Brief | `editclone brief --editor ID --out FILE` | one chosen editor's taste (thinking order, surfaces, budget, alphabet, asset look, checks, never list, rules, usable effects) for the apply planner; the planner brief itself holds no editor's taste |
| Doctor | `editclone doctor` | is this computer ready: packages, FFmpeg filters, Node and HyperFrames, speech and OCR models, GPU, library; says what to run for anything missing |
| Gates | `editclone gates final.mp4` | black, empty and frozen stretches; loudness (-14 LUFS, true peak); sound/picture sync; text big enough (30 px at a 1080 shorter side) and readable at phone width. A failing gate exits 1; a gate that could not run says SKIPPED and is never a pass |

The skill (`skill/SKILL.md`) drives the agents: watchers (`skill/references/watcher.md`), effect builders (`skill/references/effect-builder.md`) and the apply planner (`skill/references/apply-planner.md`). Which model does what is set in `skill/models.json` (`watch`, `interpret`, `final`), not in code. The rule everything follows: **where the condition is not seen, do nothing.**

The older numeric path (`measure`, `card`, `plan --auto`, `render`, `check`) still works and gives the agents a map and a cross-check. `check` now fills its hard gates from `editclone gates` (file, black/frozen, loudness, sync); the gates nothing measures yet stay `skip` and are printed as not checked, and a measure that was not measured on either side no longer counts as "in range".

## Voice chain and gates

Whisper run once over a whole recording swallows retakes: a phrase said twice 0.08 s apart comes out as one long word. `editclone voice` transcribes chunk by chunk, transcribes every speech island alone, and looks for hidden restarts three ways (a pause inside an island whose halves start alike, a dip inside a stretched word, an island whose own transcript says the same thing twice). It proposes retake cuts that keep the LAST take and never cuts a deliberate double like "very very". A reviewer (an agent) checks the list in `map.md`; after the preview is cut, a repeat gate transcribes it again and refuses to write the listening page while a repeat is left. Pauses are tightened to measured targets (sentence end 0.10 s, comma 0.07 s, inside a sentence 0.06 s), every join sits in silence with a 30 ms fade, and a join that is loud at its edge is widened or dropped. The language is a setting (`--lang`, or detected once); Turkish casing rules apply only to Turkish.

Settings, all optional: `EDITCLONE_WHISPER_MODEL` (default `large-v3-turbo`, never downloaded), `EDITCLONE_WHISPER_DEVICE` (`auto`/`cuda`/`cpu`), `EDITCLONE_CUDA_DLL` (a folder with cuBLAS/cuDNN on Windows), `EDITCLONE_DEEPFILTER` (the DeepFilterNet `deep-filter` program; without it the voice is not denoised and the run says so), `EDITCLONE_EASYOCR_DIR` (EasyOCR weights for the text gate; default `~/.EasyOCR/model`).

## What runs where, and what it costs

| Runs on your computer (free, open source, no account) | Runs in Claude (your own subscription) |
|---|---|
| The engine: `prepare`, `frames`, `collate`, `verify`, `library`, `brief`, `voice`, `matte`, `apply`, `sbs`, `gates`, `doctor`. FFmpeg, local Whisper (faster-whisper), HyperFrames (Node), MODNet/ONNX Runtime with MediaPipe and plain-card fallbacks, optional EasyOCR and DeepFilterNet. | The agents of the skill: watchers that look at every frame, the interpreter that turns the timeline into rules, effect builders that re-draw an effect, the planner that writes the edit, the reviewer of the voice cut. |

**You need a Claude subscription with Claude Code** (the agents run on it). EditClone has no paid tier, key or server of its own, and it never calls a model from the engine. Videos, frames and sound stay on your disk; the agents read the prepared strips through Claude Code like any other file you show it.

Measured on the reel above:

- Watching a 29 s reel with Opus watchers: about 1.5 to 2 million tokens.
- Learning one effect (taking it apart, re-drawing, comparison rounds, generalization check): about 200,000 to 500,000 tokens.
- Applying to a new recording (voice review, scene plan, edit, check): far less than learning; not measured precisely yet.

Learning is the expensive part and happens once per editor; a learned editor is reused for every new recording.

## What it cannot do yet

- **Plan a recording the editor has never seen, on its own.** Today the planner agent writes the apply plan from the rules and the engine checks and renders it; turning `rules.json` into a plan for a new recording without that hand-holding is the next step, and it has not been tried beyond the reel.
- **Learn where an editor cuts speech.** That needs the uncut raw recording and the editor's final of the same recording. The reel we learned from had been cut before it reached the editor, so no cut rule exists yet.
- **Use the editor's fonts.** Re-drawings use open fonts (Inter), so text is close to the original but not the same typeface.
- **Hear.** Watchers read words and sound-hit times; which music or sound effect was used is not learned.
- **Re-draw everything.** Text motion, wipes, zooms, light leaks, pages and layered depth can be re-drawn. A single portrait speaker can be matted locally for card composites; custom 3D models, smoke and fluids still cannot, and the library says so (`not_reproducible`).
- **Reorder footage in apply.** Kept ranges must follow the recording's order.

## Privacy

Videos you learn from never leave your computer. A library record holds descriptions, rules and our own re-drawn recipes. Frames of the reference live only in a record's `evidence/` and `compare/` folders; every check skips them and `library export` leaves them out.

## Install

Tell Claude, in any Claude Code (terminal, VS Code extension, desktop app):

```
install https://github.com/furkancavlak/editclone
```

(Turkish works too: "https://github.com/furkancavlak/editclone kur". A local folder or a `.bundle` file instead of the URL works the same.) Claude follows [INSTALL.md](INSTALL.md): it clones the repository to `~/editclone`, copies the skill into `~/.claude/skills/editclone/` with the engine's full path written into it, and runs the setup in the background (about 2.5 GB of downloads, 4-5 GB of disk, 15-45 minutes depending on the connection, once; ~1.1 GB more with an NVIDIA GPU). You never open a terminal. If a system tool needs your permission (for example git or FFmpeg on Linux), Claude shows you the one command to run.

Then just ask Claude, in your own words: "learn this editor from these finished videos: ...", "edit my raw recording with <editor name>". To update: "update EditClone" (Claude pulls the clone and runs the setup again).

What the setup puts on your computer: a Python environment with the engine in `~/.editclone/` (portable Node.js there too when yours is missing or old), FFmpeg through winget (Windows) or Homebrew on macOS when missing, HyperFrames and its headless Chrome, the speech model, OCR weights, pinned MODNet and MediaPipe person-matting models with their NOTICE, and your library in `~/editclone-library`. Speech uses your NVIDIA GPU only when a test transcription on it worked; otherwise the CPU. `editclone where` shows every path; `editclone setup` can be run again and skips files already present.

The repository is public: cloning it needs no GitHub account or login. If cloning from a URL fails, Claude first checks the URL, whether the repository is reachable and git's own error message; it asks you to sign in only when the source really is a private repository (for example your own private fork). A local folder or a `.bundle` file never needs a login: Claude checks the path and git's error message (`git ls-remote` works for all three source types).

**Or as a plugin** (where `/plugin` is available, e.g. Claude Code in a terminal; not in the VS Code extension): `/plugin marketplace add furkancavlak/editclone`, then `/plugin install editclone@editclone`; from a shell: `claude plugin marketplace add furkancavlak/editclone` and `claude plugin install editclone@editclone`. Use one way, not both.

**Moving the code by file** (no network to GitHub): `python scripts/bundle.py editclone.bundle` writes a bundle with a default branch and proves that it clones; on the other computer tell Claude "install <path to editclone.bundle>".

## Install for development (contributors)

1. **Python 3.12** (3.12 is what the tests run on; the fast tests also passed on 3.14 on a second computer). **Node.js 22.19 or newer.** **FFmpeg** on PATH, a "full" build (with libx264, loudnorm, ebur128; drawtext is used when present).
2. Get the code and install it in its own environment (paths with spaces and non-English letters are fine):
   ```
   git clone <this repository> editclone
   cd editclone
   python -m venv .venv          (several Pythons on Windows: py -3.12 -m venv .venv)
   .venv/Scripts/activate        (Windows)   |   source .venv/bin/activate   (macOS, Linux)
   pip install -e .[dev]
   npm install
   ```
   Optional: `pip install -e .[ocr]` (the text gate; EasyOCR and PyTorch, large) and `pip install -e .[loudness]`.
3. **Speech model, once.** The engine never downloads anything (only `editclone setup` does). Fetch the Whisper model into your Hugging Face cache yourself:
   `python -c "from faster_whisper import WhisperModel; WhisperModel('large-v3-turbo')"`. Without an NVIDIA GPU it runs on the CPU (int8): slower, same words.
4. **Check:** `editclone doctor`. Every `MISSING` line says what to run. The last line must be `RESULT: READY`.
5. **Skill:** load the checkout as a plugin for one session: `claude --plugin-dir <checkout>`. Its `bin/editclone` launcher uses the per-user environment in `~/.editclone` (run `bin/editclone setup --no-install-skill` once; it installs the engine from this checkout, editable; without `--no-install-skill` it would also copy the skill into `~/.claude/skills/`, as for a plain install); your `.venv` stays yours for tests.
6. **Tests (optional):** `python -m pytest -m "not slow"` (fast), `python -m pytest` (all, renders included).
7. **Plugin manifests:** `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json`; check them with `claude plugin validate .`. The setup is `scripts/bootstrap.py` (standard library only; for a plain clone it also installs the skill, see `INSTALL.md`), the launcher `scripts/launch.py` behind `bin/editclone` and `bin/editclone.cmd`. The product name is temporary: `docs/RENAME.md` lists every place it lives.

Settings, all optional: `EDITCLONE_HOME` (the per-user environment folder; default `~/.editclone`), `EDITCLONE_LIBRARY` (the library folder; default `~/editclone-library`), `EDITCLONE_CACHE`, `EDITCLONE_FFMPEG` / `EDITCLONE_FFPROBE` / `EDITCLONE_NODE`, `EDITCLONE_HYPERFRAMES`, the voice settings above. `EDITCLONE_REPO` does not need to be set: the engine points recipes at this checkout itself.

Contracts: `docs/contracts.md` and `schemas/`.

## License

MIT. See `LICENSE` and `THIRD_PARTY_NOTICES.md`.

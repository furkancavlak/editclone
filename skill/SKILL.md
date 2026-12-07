---
name: editclone
description: Learn how a video editor edits from the editor's FINISHED videos (every frame watched), keep it in a local library, and edit the user's own RAW recording the same way. Sets itself up on this computer on first use. Use when the user wants to learn an editor or one effect from finished videos ("learn this editor from these videos", "editörü öğren", "learn this effect", "bu efekti öğren"), browse what was learned, or edit their raw recording in a learned editor's style ("edit my raw with <name>", "ham videoyu <isim> ile editle", "apply", "uygula").
---

# EditClone

Two kinds of video, never mixed up:

- **Finished videos** (an editor's published, already-edited work) are what the style is **learned** from.
- **The raw recording** (the user's own unedited footage) is what gets **edited**, in a learned editor's style. Raw files are never modified.

The intelligence is in the models you run; the skill gives tools and briefs. The engine (the `editclone` command) prepares what agents look at, checks what they write and renders the result. It never calls a model. Binding formats: `${CLAUDE_PLUGIN_ROOT}/docs/contracts.md` and `${CLAUDE_PLUGIN_ROOT}/schemas/`.

## The engine command

Every engine command in this skill and its briefs is written `editclone <command>`. What that means depends on how this skill was installed; for a plain install (the repository cloned, see `INSTALL.md`) the setup rewrites the part between the two markers below in its copy of this file.

<!-- engine-command -->
Installed as a Claude Code plugin: the plugin puts `editclone` on the PATH of the Bash tool (and of the PowerShell tool on Windows). If a shell says it is not found, call it by its full path instead:

- Bash (macOS, Linux, Git Bash): `sh "${CLAUDE_PLUGIN_ROOT}/bin/editclone" <command>`
- PowerShell or cmd: `& "${CLAUDE_PLUGIN_ROOT}/bin/editclone.cmd" <command>`

If `${CLAUDE_PLUGIN_ROOT}` above is shown literally (not replaced by a folder), this is not a plugin install: read `ENGINE.md` next to this file for the engine command, or, when there is none, follow `INSTALL.md` of the repository.
<!-- /engine-command -->

Give that same line to every agent you spawn (watchers, builders, planner), so they call the engine the same way. Never run `python -m editclone` from a source checkout and never make a virtual environment yourself: the launcher keeps the engine in its own environment in the user's home folder (`~/.editclone`) and re-links it after an update. Two helpers for agents' own scripts: `editclone python FILE` (the engine's Python and settings) and `editclone hyperframes ...` (the pinned HyperFrames CLI). `editclone where` prints where everything lives.

## Setup (automatic, before anything else)

The user only talks; you do the setup. Do not ask them to open a terminal.

1. Run `editclone doctor`. If its last line is `RESULT: READY`, skip to the user's request.
2. Otherwise (or when it exits 3 "not set up"), tell the user in one line, then start the setup **in the background** (Bash tool with `run_in_background`; it outlives the 10-minute limit of a foreground command):
   - first time: "Setting up EditClone on this computer, once: about 2.5 GB of downloads (speech model, Python packages, a headless Chrome; plus ~1.1 GB of GPU libraries when an NVIDIA GPU is present) and 4-5 GB of disk; 15-45 minutes depending on the connection."
   - `editclone setup`
   Before that, if the disk has less than about 6 GB free, say so: the setup stops with a clear message when space runs out.
   While it runs you may read the user's files and plan; do not start engine commands. When it finishes, read its last lines.
3. Its last line says what happened:
   - `SETUP: READY` -> continue with the user's request.
   - `SETUP: NEEDS THE USER` -> a system tool could not be installed without them (no admin rights, a prompt). Show the user the exact command printed under `ASK THE USER TO RUN`, ask them to run it once (or offer to run it yourself if they agree), then run `editclone setup` again.
   - `SETUP: FAILED` or `NOT READY` -> read the lines above it and the log it names; fix what is fixable (disk space, a network error: run it again) and tell the user plainly what is missing.
4. Re-running `editclone setup` is always safe and fast when nothing changed. After an update the launcher re-links the engine (and, for a plain install, copies this skill again) by itself before the next command.

**"Update EditClone"** ("EditClone'u güncelle"): plugin install -> `/plugin update editclone@editclone` (or `claude plugin update editclone@editclone`). Plain install -> `git -C <the clone> pull --ff-only` (the clone's folder is named in the lines above), then `editclone setup` in the background; it copies the new skill over this one. Tell the user that a changed skill is read by Claude in the next conversation.

What the setup installs and where: a Python virtual environment with the engine and its packages in `~/.editclone/venv`; FFmpeg (winget on Windows, Homebrew on macOS) if missing; Node.js (portable, into `~/.editclone/tools`) if missing or older than 22.19; HyperFrames into the plugin folder (or the clone) and its headless Chrome into `~/.cache/hyperframes`; the speech model (faster-whisper large-v3-turbo) into the Hugging Face cache; OCR weights into `~/.EasyOCR/model`; the library folder `~/editclone-library` unless `EDITCLONE_LIBRARY` is set. Speech runs on the GPU only when a test transcription on it worked, else on the CPU (same words, slower). Its decisions are in `~/.editclone/config.json`; anything the user sets in the environment wins.

## Models

Read `~/.editclone/models.json` if it exists, else `${CLAUDE_SKILL_DIR}/models.json`, before spawning any agent:

```json
{"watch": "claude-sonnet-5-5", "interpret": "claude-opus-5-5", "edit": "claude-opus-5-5", "final": "session"}
```

- `watch`: the model of every watcher agent (one per chunk, never a whole video per agent). Sonnet by default: on the hardest chunk of the reference reel it matched 28 of Opus's 30 events (the other two were merged or a style note), start error 0.3 frames on average, every strip opened, at about a fifth of the cost.
- For a two-pass survey use `survey` if set, else `watch`. For detail review use `detail` if set, else `interpret`.
- `edit`: everything in Apply: the cut review, the scene plan, the apply plan, frame checks and fixes. Opus by default.
- `interpret`: collating, turning the timeline into rules, effect builders, planning an edit, reviewing output.
- `final`: final wording of `style.md`, `rules.json` and effect descriptions. `"session"` means: do it yourself in the main conversation, do not delegate.

Pick the agent model from these names (for example `claude-opus-5-5` -> `opus`). If the user wants other models, write their choice to `~/.editclone/models.json` (same keys; the skill's own copy is replaced on every update); do not hard-code a model anywhere else. A cheaper `watch` model is fine only if it catches as much as the stronger one on the probe video (`${CLAUDE_PLUGIN_ROOT}/tests/fixtures/make_probe.py`, contracts section 22).

## The one rule

**Where the condition is not seen, do nothing.** A watcher records only what it saw. A rule fires only where its `when` holds and no `not_when` holds; otherwise the edit stays plain (`"otherwise": "nothing"`). A planner never adds an effect "because it would look nice", and never fills a gap with a guess. Unsure is written down as unsure.

## Learn (an editor or an effect, from FINISHED videos)

The input is the editor's finished, published videos (or a 10-15 s clip of one effect), never a raw recording.

1. **Prepare.** `editclone prepare <video> --out WORK [--lang tr]`. Every frame becomes strips, difference strips and an overview; the video is split into chunks (`WORK/prepare.json`). Nothing is dropped.
2. **Watchers.** One agent per chunk, model `watch`, all chunks in parallel, each with the brief `${CLAUDE_SKILL_DIR}/references/watcher.md` (give it `WORK` and its chunk id). Each writes `WORK/observations/cNN.json` and runs `editclone verify` on it until it passes.
3. **Collate.** `editclone collate WORK` -> `WORK/learned-timeline.json`. Read its `crosscheck`: every `engine_only` and `watchers_only` range is looked at again (a watcher with `editclone frames WORK --range A-B`) before anything is concluded. Neither side is assumed right.
   For the opt-in lower-cost survey, prepare with `--watch-mode survey`. Give each survey watcher its chunk and the watcher brief. First collate produces a provisional timeline and a detail queue. Assign those requests to the detail reviewer with the same brief. Then run `collate WORK --require-coverage`. Report the exact prepared and verified presented frame counts. If the host has no independently retained image responses, report presentation unverified. Keep the standard width as the default pending a scored cost comparison.
4. **Interpret** (model `interpret`). Group the timeline's events into effects (what repeats as one composite move) and into rules (which kind of word or moment triggers what). For each effect worth keeping, start step 5. Count honestly: one video gives at most `candidate` (seen twice or more) or `observation` (seen once); `rule` needs two different videos (contracts section 20).
   **Only this editor's own moves.** A move may point to a library recipe only when that recipe was learned from this editor's videos, or when its side-by-side against THIS editor's frames shows the same move (then add a `checked_against` entry to its `effect.json`). Never map a move to a recipe because it is "close" or already on the shelf: a look the editor's videos do not show must not enter this editor's profile. A move without such a recipe is built in step 5; until then the plan uses its plainest form (a hard swap). `editclone brief` marks every other effect `usable: false` ("not this editor's move").
   **The editor's language, not only the letters.** A record that holds correct effects but the wrong rhythm makes a flat edit. Before writing rules, measure and write all of these (planner fields in `design.json`):
   - *Moves vs content.* Everything that moves is a move: hearts flying, a carousel turning, a line drawing itself, a map growing into a card, a counter rolling, a logo strobing. Only the object itself (a logo, a name, a number, a photo) is content. For every item you put into `reference_content`, ask "does it move?"; if yes, the motion is a move and gets an effect.
   - *Density.* Count big graphic events per second from the timeline, the first 5 s separately from the body, and write the measured numbers into `budget.events_per_s` (`hook`, `body`) and `budget.hook_events_first_3s`. Never round a measured 0.5 s into "every 2-4 s".
   - *Stacks.* Events that start within 15 frames of each other form a stack. Write compound rules ("join = flash + new angle + push start + graphic entry") and never write a prohibition ("no graphic during a punch") unless the editor's frames show that prohibition; an engine limit is not the editor's taste.
   - *Sound.* From `measure.json` sound hits and the watchers' sfx ties: `sound.sfx_per_10s`, `sound.sfx_on_join_share`, which moves get a whoosh or hit, and whether there is a music bed. Never write "not measured" when the measurement file has it.
   - *Look.* Mean brightness and saturation of the editor's picture (`look.luma_mean`, `look.saturation_mean`; ffmpeg `signalstats` at 4 fps), so the edit gets a grade to match.
   - *Footage.* What footage this language needs (`footage_requirements`: framing, headroom, camera motion, light), so `editclone brief` can warn the owner when a raw recording cannot carry it.
   - *Variants and life.* For every effect list all of its looks in the references (e.g. a giant word: dark, photo-filled, neon, red in front of the person) and its life (grows with the push, bobs, plays, smears with the transition); builders draw at least two variants.
   - *"Cannot be done" only after a try.* A move is marked impossible only after a builder tried a recipe for it.
5. **Effect builders.** One agent per effect, model `interpret`, brief `${CLAUDE_SKILL_DIR}/references/effect-builder.md`. It re-draws the effect in our own code (`recipe/`), compares it with the reference frame by frame (`compare/`), runs the generalization check and writes the `## Where the editor uses it` section of `notes.md` (every instance, the trigger, and where the trigger held but the editor did not use it).
6. **Owner approval.** Show the owner the side-by-side video of each effect (reference | ours, frame numbers on screen; `editclone sbs REF OURS --out FILE`). Only the owner's "yes" turns `status` into `accepted`. A taste change from the owner ("make the zooms ease in and out") goes into the editor's `overrides.json` (contracts section 23), never into the learned record: the record keeps what the editor did, the override keeps what the owner prefers.
7. **Library.** Write the editor record (`editor.json`, `rules.json`, `style.md`, `timeline/<sha12>.json`, optional `effects.json`) with model `final`, then `editclone library check` (whole library) until it passes. Rules come from the effects' "Where" sections: `when`, `not_when`, `counter_examples` and `evidence` ranges.

What never goes into a record that can be shared: the reference's pixels, sound, music or fonts. Comparison images live in `evidence/` and `compare/`, which every export skips (`editclone library export`).

## Apply (edit the user's RAW recording): pick the editor, five steps, one gate

The owner's order, never merged or reordered: **0 pick the editor -> 1 transcript -> 2 cut -> 3 scene plan -> owner approves -> 4 edit -> 5 check (gates + eyes) -> owner sees it.** Model `interpret`, brief `${CLAUDE_SKILL_DIR}/references/apply-planner.md`. Work folder `REC/` per recording. Never modify the raw files.

The brief holds only questions and the order of work; **all taste comes from the chosen editor's profile** (contracts section 24). Ten editors in the library give ten different edits of the same recording, each one as if that editor made it.

0. **Which editor for this video?** The owner usually says it by name: "edit this raw with <name>" / "ham videoyu <isim> ile editle". `--editor` accepts the record id, the editor's `title` or any of its `aliases` in editor.json, matched without case or accents. `editclone library list` shows the editors (videos learned, rules, candidates). If no name was given, ask the owner which one; never choose yourself when there is more than one. Then `editclone brief --editor <id> --out REC/planner-inputs.json`: that editor's thinking order, surfaces, structure, budget, alphabet, asset look, checks, never list, rules, usable effects and used objects in one file. Tell the owner about every `missing` field it prints.
1. **Transcript (voice chain).** One pass of Whisper over a whole recording swallows retakes (a phrase said twice 0.08 s apart came out as one 2.67 s word), so the transcript comes from the voice chain, not from `measure`: `editclone voice prepare <recording> --out REC/voice [--lang <code>] [--script FILE]` -> `REC/voice/words.json` (every take, chunk by chunk, recording time), `map.md`, `manual-draft.json`. Fix ASR errors (spelling, names, numbers) into `REC/words.json`; keep the times.
2. **Cut (voice chain + owner's ear).** The reviewer reads `map.md` from start to end: the islands (an island that says the same thing twice is a retake), every SUSPICIOUS spot (scans A, B, C), the automatic proposals. It copies `manual-draft.json` to `manual.json`, cuts every earlier take (the LAST take stays) and writes repeats that stay on purpose ("one by one", a slow product name) into `"deliberate"`. Unsure = not cut, listed. `editclone voice manual REC/voice` renders the preview and runs the **repeat gate**; fix `manual.json` until the last line is `RESULT: PASSED`, never edit around a failed gate. Show `REC/voice/check.html` to the owner (listen, tick wrong cuts); their one sentence goes to `editclone voice apply REC/voice --sentence "Voice check: ..."` -> `keep.json` (`editmetry.voice-keep/v1`, kept ranges of the recording) and `final-words.json`. Write `REC/cut.md` (kept ranges, output timeline per sentence, what was dropped and why, total). Tweaks made while planning go under `## after-plan tweaks`; the cut is never redone from scratch. `RESULT: PARTIAL` or a `SKIPPED:` line (no speech model, `--fast`) means something was not checked: say so to the owner, do not call it done.
3. **Scene plan.** Write `REC/scene-plan.md` in the editor's own thinking order (`profile.thinking_order` and the `profile.read_first` files): per sentence its job, surface, what is on it, its changes on which words, the rule or profile field that says so, a copy check, and a source for every scene object (`owner-data` / `generated` with the exact prompt in the profile's asset look / `drawn`). Read `used_objects` first: an object an earlier edit used is not picked again unless the script's idea is literally the same. Then **STOP**: show the owner the summary at the top of the file and wait. No `apply-plan.json` before the owner's yes.
4. **Edit.** From the approved plan only: `apply-plan.json` (`editmetry.apply-plan/v1`, `"editor": "<id>"`, `keep` copied from `REC/voice/keep.json`; the planner may only drop more, never re-add a cut take) -> `editclone apply apply-plan.json --editor <id> --out OUT --draft`, fix every error -> render -> look at frames at every block change, change of state, cut, and every `profile.checks` item -> fix -> `editclone sbs <previous version> OUT/final.mp4 --out OUT/side-by-side.mp4`.
5. **Check** (before the owner sees anything). First the machine gates: `editclone gates OUT/final.mp4 [--lang <code>]` (black/empty/frozen stretches, loudness -14 LUFS and true peak, sound/picture sync, text big enough and readable at phone width). A failing gate exits 1: fix and compose again. A `SKIPPED` gate (e.g. the OCR extra is not installed) is not a pass: tell the owner which gate did not run. Then watch the output frame by frame and answer for every scene object: (a) is it copied from the editor's reference videos? (b) does it repeat one of our earlier edits (`used_objects`)? (c) did it come from THIS script, or could it be dropped into another video unchanged (then it is decoration)? (d) would the editor deliver this (`profile.never`, `profile.checks`)? Render again ONLY on a real violation: (a) yes, (b) yes without the owner's permission, (c) it could be dropped into another video unchanged, or (d) no. An object that is not copied, does not repeat an earlier one, belongs to this script and passes the profile checks is accepted; do not re-render it. Only scene content is checked; the alphabet stays identical on purpose. Then append `{video, date, object, scenes}` to the editor's `used-objects.json` and show the owner.

**Alphabet, not content.** The effects in `profile.alphabet` are letters every video of that editor may use. What a reference video showed (`profile.reference_content`, and the scene objects named in the prose files) belongs to that video and is never reused. A new recording gets its scenes designed from its own script; an effect whose content came from a reference may lend its look and motion, never its objects.

## Cost (measured)

About 200-500k tokens per learned effect (builder rounds included) and about 1.5-2M tokens for watching a 29 s reel with Opus watchers. This runs on the user's own Claude subscription.

## Naming an editor

Every learned editor gets a short name the owner picks (ask when a new editor's first videos arrive; suggest two or three if they want). Store it in the record's editor.json: `title` = the name as the owner writes it, `aliases` = other spellings or nicknames. The folder id stays a lowercase ascii slug of the name. From then on "<name> ile editle" selects that editor.

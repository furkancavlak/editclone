---
name: editmetry
description: Learn how a video editor edits, or how one effect is built, by watching every frame of finished videos, keep it in a local library (Editors and Effects shelves), and apply it to the user's own recording. Use when the user wants to learn an editor's style from finished videos ("learn this editor", "editörü öğren"), learn a single effect from a 10-15 s clip ("learn this effect", "bu efekti öğren"), check or browse what was learned, or edit their own recording in a learned style ("apply", "uygula", "bu kaydı o editör gibi kurgula").
---

# Editmetry

The intelligence is in the models you run; the repository gives tools and briefs. The engine (`python -m editmetry ...`, run from the editmetry checkout with its `.venv`) prepares what agents look at, checks what they write and renders the result. It never calls a model. Binding formats: `docs/contracts.md` and `schemas/` in the checkout.

## Models

Read `models.json` next to this file before spawning any agent:

```json
{"watch": "claude-opus-5-5", "interpret": "claude-opus-5-5", "final": "session"}
```

- `watch`: the model of every watcher agent (one per chunk).
- `interpret`: collating, turning the timeline into rules, effect builders, planning an edit, reviewing output.
- `final`: final wording of `style.md`, `rules.json` and effect descriptions. `"session"` means: do it yourself in the main conversation, do not delegate.

Pick the agent model from these names (for example `claude-opus-5-5` -> `opus`). If the user wants other models, they edit `models.json`; do not hard-code a model anywhere else. A cheaper `watch` model is fine only if it catches as much as the stronger one on the probe video (`tests/fixtures/make_probe.py`, contracts section 22).

## The one rule

**Where the condition is not seen, do nothing.** A watcher records only what it saw. A rule fires only where its `when` holds and no `not_when` holds; otherwise the edit stays plain (`"otherwise": "nothing"`). A planner never adds an effect "because it would look nice", and never fills a gap with a guess. Unsure is written down as unsure.

## Learn (an editor or an effect)

1. **Prepare.** `python -m editmetry prepare <video> --out WORK [--lang tr]`. Every frame becomes strips, difference strips and an overview; the video is split into chunks (`WORK/prepare.json`). Nothing is dropped.
2. **Watchers.** One agent per chunk, model `watch`, all chunks in parallel, each with the brief `references/watcher.md` (give it `WORK` and its chunk id). Each writes `WORK/observations/cNN.json` and runs `python -m editmetry verify` on it until it passes.
3. **Collate.** `python -m editmetry collate WORK` -> `WORK/learned-timeline.json`. Read its `crosscheck`: every `engine_only` and `watchers_only` range is looked at again (a watcher with `python -m editmetry frames WORK --range A-B`) before anything is concluded. Neither side is assumed right.
4. **Interpret** (model `interpret`). Group the timeline's events into effects (what repeats as one composite move) and into rules (which kind of word or moment triggers what). For each effect worth keeping, start step 5. Count honestly: one video gives at most `candidate` (seen twice or more) or `observation` (seen once); `rule` needs two different videos (contracts section 20).
5. **Effect builders.** One agent per effect, model `interpret`, brief `references/effect-builder.md`. It re-draws the effect in our own code (`recipe/`), compares it with the reference frame by frame (`compare/`), runs the generalization check and writes the `## Where the editor uses it` section of `notes.md` (every instance, the trigger, and where the trigger held but the editor did not use it).
6. **Owner approval.** Show the owner the side-by-side video of each effect (reference | ours, frame numbers on screen; `python -m editmetry sbs REF OURS --out FILE`). Only the owner's "yes" turns `status` into `accepted`. A taste change from the owner ("make the zooms ease in and out") goes into the editor's `overrides.json` (contracts section 23), never into the learned record: the record keeps what the editor did, the override keeps what the owner prefers.
7. **Library.** Write the editor record (`editor.json`, `rules.json`, `style.md`, `timeline/<sha12>.json`, optional `effects.json`) with model `final`, then `python -m editmetry library check` (whole library) until it passes. Rules come from the effects' "Where" sections: `when`, `not_when`, `counter_examples` and `evidence` ranges.

What never goes into a record that can be shared: the reference's pixels, sound, music or fonts. Comparison images live in `evidence/` and `compare/`, which every export skips (`python -m editmetry library export`).

## Apply (to the user's recording): five steps, one gate

The owner's order, never merged or reordered: **1 transcript -> 2 cut -> 3 scene plan -> owner approves -> 4 edit -> 5 check (gates + eyes) -> owner sees it.** Model `interpret`, brief `references/apply-planner.md`. Work folder `REC/` per recording. Never modify the raw files.

1. **Transcript (voice chain).** One pass of Whisper over a whole recording swallows retakes ("Beni takip al, Beni takip al" said 0.08 s apart came out as one 2.67 s word), so the transcript comes from the voice chain, not from `measure`: `python -m editmetry voice prepare <recording> --out REC/voice [--lang <code>] [--script FILE]` -> `REC/voice/words.json` (every take, chunk by chunk, recording time), `map.md`, `manual-draft.json`. Fix ASR errors (spelling, names, numbers) into `REC/words.json`; keep the times.
2. **Cut (voice chain + owner's ear).** The reviewer reads `map.md` from start to end: the islands (an island that says the same thing twice is a retake), every SUSPICIOUS spot (scans A, B, C), the automatic proposals. It copies `manual-draft.json` to `manual.json`, cuts every earlier take (the LAST take stays) and writes repeats that stay on purpose ("tek tek", "kare kare", a slow product name) into `"deliberate"`. Unsure = not cut, listed. `python -m editmetry voice manual REC/voice` renders the preview and runs the **repeat gate**; fix `manual.json` until the last line is `RESULT: PASSED`, never edit around a failed gate. Show `REC/voice/check.html` to the owner (listen, tick wrong cuts); their one sentence goes to `python -m editmetry voice apply REC/voice --sentence "Voice check: ..."` -> `keep.json` (`editmetry.voice-keep/v1`, kept ranges of the recording) and `final-words.json`. Write `REC/kesme.md` (kept ranges, output timeline per sentence, what was dropped and why, total). While step 3 is written the cut may be fine-tuned (keep a breath so a block can settle, hide a jump cut under a transition); such tweaks go under "plan sonrası ayar" in `kesme.md`. The cut is never redone from scratch. `RESULT: PARTIAL` or a `SKIPPED:` line (no speech model, `--fast`) means something was not checked: say so to the owner, do not call it done.
3. **Scene plan.** Write `REC/sahne-plani.md` by the editor's own thinking order (`neden.md` and `design-language.md` in the editor record, when present): this video's single object, then per sentence the surface, the object, its state changes on which words, the rule that says so, what stays on the face, a copy check per scene, and a source (`kaynak`) for every scene object: (1) the owner's real data, only where the sentence claims a real number or proof (ask the owner); (2) a generated asset (photo, realistic UI screen, glossy 3D-style logo or icon) with the exact image prompt written in the plan, after checking the owner's asset shelf for one that fits; (3) drawn in code, only for abstract marks the editor also draws (lines, paths, glyphs). Assets are not generated before the owner approves the plan. Read the editor's used-objects registry `LIB/editors/<editor>/kullanilan-nesneler.json` first: an object already used is not picked again unless the script's idea is literally the same (then redraw it differently and say so). Then **STOP**: show the owner the summary at the top of the file and wait. No `apply-plan.json` before the owner's yes.
4. **Edit.** From the approved plan only: `apply-plan.json` (`editmetry.apply-plan/v1`, `keep` copied from `REC/voice/keep.json` `raw_start_s`/`raw_end_s`; the planner may only drop more, never re-add a cut take) -> `python -m editmetry apply apply-plan.json --out OUT --draft`, fix every error -> render -> look at frames at every block change, state change and cut -> fix -> `python -m editmetry sbs <previous version> OUT/final.mp4 --out OUT/side-by-side.mp4`.
5. **Check** (before the owner sees anything). First the machine gates: `python -m editmetry gates OUT/final.mp4 [--lang <code>]` (black/empty/frozen stretches, loudness -14 LUFS and true peak, sound/picture sync, text readable at phone width). A failing gate exits 1: fix and compose again. A `SKIPPED` gate (e.g. the OCR extra is not installed) is not a pass: tell the owner which gate did not run. Then watch the output frame by frame and answer for every scene object: (a) is it copied from the editor's reference videos? (b) does it repeat one of our earlier edits (`kullanilan-nesneler.json`)? (c) did it come from THIS script, or could it be dropped into another video unchanged (then it is decoration)? (d) would the editor deliver this? Any "no" -> fix and render again. Only scene content is checked; the concept (page world, transitions, captions, motion) stays identical on purpose. Then append `{video, date, object, scenes}` to `kullanilan-nesneler.json` and show the owner.

**Alphabet, not content.** Learned effects are letters: light leak, settle-out / push-in, captions, word fade-in, the page world (paper, sun, ink, fonts), motion curves. What a reference video drew on its pages (a folder, a staircase line, list icons, a product, `%`/`$` glyphs) belongs to that video and is never reused. A new recording gets its scenes designed from its own script; a page effect whose content came from a reference (for example `card-list-page`, `path-metaphor-page`) may lend its world and motion, never its objects.

## Cost (measured)

About 200-500k tokens per learned effect (builder rounds included) and about 1.5-2M tokens for watching a 29 s reel with Opus watchers. This runs on the user's own Claude subscription.

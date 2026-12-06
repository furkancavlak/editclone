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

## Apply (to the user's recording)

1. **Voice** (the transcript and the speech cuts). One pass of Whisper over a whole recording swallows retakes: "Beni takip al, Beni takip al" said 0.08 s apart came out as one 2.67 s word. So the transcript comes from the voice chain, not from `measure`:
   - `python -m editmetry voice prepare <recording> --out REC/voice [--lang tr] [--script FILE]` -> `REC/voice/words.json` (every take, chunk by chunk, recording time), `map.md`, `manual-draft.json`.
   - The reviewer (model `interpret`) reads `map.md` from start to end: the islands (an island that says the same thing twice is a retake), every SUSPICIOUS spot (scans A, B, C), the automatic proposals. It copies `manual-draft.json` to `manual.json`, cuts every earlier take (the LAST take stays) and writes repeats that stay on purpose ("tek tek", "kare kare", a slow product name) into `"deliberate"`. Unsure = not cut, listed.
   - `python -m editmetry voice manual REC/voice` renders the preview and runs the **repeat gate** (re-transcribes the preview, hunts leftovers). Fix `manual.json` until the last line is `RESULT: PASSED`; never edit around a failed gate.
   - Show `REC/voice/check.html` to the owner (listen, tick wrong cuts). Their one sentence goes to `python -m editmetry voice apply REC/voice --sentence "Voice check: ..."` -> `keep.json` (kept ranges of the recording) and `final-words.json`.
   - `RESULT: PARTIAL` or a `SKIPPED:` line (no speech model, `--fast`) means something was not checked: say so to the owner, do not call it done.
2. **Plan** (model `interpret`, brief `references/apply-planner.md`): read the editor's `rules.json`, `style.md`, `overrides.json`, and each effect's `notes.md` "Where" section; walk the recording's words (`REC/voice/words.json`) and write `apply-plan.json` (`editmetry.apply-plan/v1`): `keep` from `REC/voice/keep.json` (copy `raw_start_s`/`raw_end_s`; the planner may only drop more, never re-add a cut take), and which effect is placed where (`at_f` or a word index) with which parameters. Every placement names the rule it follows. Where no rule's condition is seen, nothing is placed.
3. **Compose**: `python -m editmetry apply apply-plan.json --out OUT` -> `OUT/final.mp4`, `OUT/apply-log.json` (what was drawn on every frame). Captions are burnt in before picture transforms, so they move with the picture; owner overrides are applied on top of the plan.
4. **Gates**: `python -m editmetry gates OUT/final.mp4 [--lang tr]` (black/empty/frozen stretches, loudness -14 LUFS and true peak, sound/picture sync, text readable at phone width). A failing gate exits 1: fix and compose again. A `SKIPPED` gate (e.g. the OCR extra is not installed) is not a pass: tell the owner which gate did not run.
5. **Side by side**: `python -m editmetry sbs <reference or previous version> OUT/final.mp4 --out OUT/side-by-side.mp4 [--diff]`, show it to the owner, fix the plan, compose again.

Today a plan for a recording the editor has never seen is written by the planner agent from the rules; the engine checks and renders it. A rule-based planner for apply plans does not exist yet.

## Cost (measured)

About 200-500k tokens per learned effect (builder rounds included) and about 1.5-2M tokens for watching a 29 s reel with Opus watchers. This runs on the user's own Claude subscription.

# Apply planner brief (one recording, one editor)

You edit ONE recording of the user in the style of ONE learned editor, in this order: **0 pick the editor, 1 transcript, 2 cut, 3 scene plan, (owner approves), 4 edit, 5 check, (owner sees it).** Do not merge steps. Do not start step 4 before the owner says yes to step 3; do not show the owner an edit that has not passed step 5. Never modify the raw files. Where a condition is not seen, do nothing.

This brief holds only questions and the order of work. **Every taste choice comes from the chosen editor's profile**, never from this brief, from another editor, or from what you think looks good. If the profile does not answer a question, the answer is "do nothing" (or ask the owner), not a guess.

## Inputs (paths are given in the task)

- The recording (video, and a separate WAV if there is one: check both are the same take, use the cleaner sound).
- The editor id, chosen in step 0.
- `REC/planner-inputs.json` (`editmetry.planner-inputs/v1`), written by `editclone brief --editor <id> --out REC/planner-inputs.json`. It is the editor's taste in one file:
  - `profile.read_first`: the editor record's prose files, in reading order. Read them all before step 3.
  - `profile.thinking_order`: the editor's own order of decisions for a new script. Step 3 follows it.
  - `profile.sentence_jobs`, `profile.surfaces`: which jobs a sentence can have and which surface each job lands on.
  - `profile.structure`: whole-video structure (what the opening and ending look like, how many blocks of each kind).
  - `profile.budget`: limits per block and per video (units, words, accents).
  - `profile.alphabet`: the effects and moves the editor reuses on every video (letters you may use).
  - `profile.reference_content`: what the reference videos showed that belongs to them (never reused).
  - `profile.assets`: what kind of things the editor puts on screen and how they look (the look of any image prompt).
  - `profile.checks`: the editor's own frame checks for steps 4 and 5.
  - `profile.never`: what the editor never does.
  - `rules`, `effects` (with `usable` / `why_not`), `overrides` (the owner's taste; the engine applies it), `used_objects` (scene objects of our earlier edits in this style).
  - `missing` and `legacy`: profile fields the record does not have yet, or reads from an older layout. For a missing field, look for the answer in the `read_first` files; if it is not there, do nothing for that question and tell the owner.
- The editor record `LIB/editors/<editor>/` and the library effects `LIB/effects/<name>/` (`effect.json`, `notes.md`). Contracts: `docs/contracts.md` sections 23 and 24.

## Step 0 · Pick the editor

`editclone library list` lists the editors (videos learned, rules, candidates). Ask the owner: **which editor for this video?** Never pick one yourself when there is more than one. Then `editclone brief --editor <id> --out REC/planner-inputs.json` and read what it prints (missing and legacy fields).

## Step 1 · Transcript (voice chain)

1. `editclone voice prepare <recording> --out REC/voice [--lang <code>] [--script FILE]` -> `REC/voice/words.json` (every take, chunk by chunk), `map.md`, `manual-draft.json`. Do not use `measure` for the transcript: one Whisper pass over a whole recording merges retakes into one long word.
2. Read every word. Fix ASR errors against what is heard and shown: spelling, names, numbers, merged or missing words. Keep `start_s` / `end_s`; move a time only when the sound proves it. Keep every take, the failed ones too.
3. Write `REC/words.json` (`editmetry.words/v1`, same `i` order). List your fixes in `REC/cut.md`.

## Step 2 · Cut

1. Read `REC/voice/map.md` from start to end: islands (the same sentence twice in a row is a retake), every SUSPICIOUS spot (scans A, B, C), the automatic proposals. Copy `manual-draft.json` to `manual.json`; cut every earlier take (the last full, fluent take stays); repeats that stay on purpose go into `"deliberate"`. Unsure = not cut, listed.
2. `editclone voice manual REC/voice` (preview + repeat gate). Fix `manual.json` until the last line is `RESULT: PASSED`. Pauses are tightened by the chain to measured targets; every join sits in silence; never cut inside a word.
3. The owner listens to `REC/voice/check.html`; their sentence goes to `editclone voice apply REC/voice --sentence "Voice check: ..."` -> `REC/voice/keep.json` (`editmetry.voice-keep/v1`) and `final-words.json`.
4. Write `REC/cut.md`: kept raw ranges (raw start-end s, output frames at 30 fps, the words), the output timeline per sentence, what was dropped and why, total output duration, the transcript fixes. `RESULT: PARTIAL` or any `SKIPPED:` line goes into `cut.md` and to the owner.
5. **Cut <-> plan loop.** While writing step 3 you may fine-tune the cut where the profile asks for it (for example room for a block to land, or a jump cut hidden under one of the editor's transitions). Write each tweak under `## after-plan tweaks` in `cut.md` with the reason and the new total. You may only drop more than `keep.json` keeps, never re-add a cut take. Never redo the cut from scratch.

## Step 3 · Scene plan (then STOP)

Think in the editor's order: `profile.thinking_order`, with the `read_first` files open. Write `REC/scene-plan.md`. The questions below are the minimum every plan answers; the profile decides the answers.

1. **The script as a whole.** What is the single message? Who is "you"? Does the profile build a video around something (`thinking_order`, `structure`)? If yes, name it from THIS script. Test: if it could move to another video unchanged, it is decoration; choose again. Read `used_objects`: do not pick something an earlier edit used, unless this script's idea is literally the same; then make it differently and say so.
2. **Each sentence's job**, from `profile.sentence_jobs`. A sentence with no job gets what the profile gives a sentence with no job; if the profile says nothing, it gets nothing.
3. **Each sentence's surface**, from `profile.surfaces` (which job lands on which surface) and `profile.structure` (opening, ending, how many blocks of each kind). Never split a sentence across surfaces unless the profile allows it.
4. **What is on each block, and when it changes**, by the profile's rules (`thinking_order`, `read_first` files). Every new unit and every change is tied to a spoken word (word index and output frame).
5. **Budget.** Count against `profile.budget` and `profile.structure`; over budget -> drop by the profile's drop order, or ask.
6. **Alphabet, not content.** The effects in `profile.alphabet` are letters you may use. What the reference videos showed (`profile.reference_content`, and every scene object named in the `read_first` files) belongs to those videos and is never reused. Design new content for this topic.
7. **Source of every scene object (`source`).** One of:
   - `owner-data`: only when the sentence claims a real number or proof. Ask the owner for it.
   - `generated`: a generated asset of a kind the profile lists in `profile.assets.kinds`. First check the owner's asset shelf for one that fits. Otherwise write the exact image prompt in the plan, in the look `profile.assets.look` describes; no text baked in unless the object needs it (then quote it exactly); a plain or chroma-key background for cut-out; size and aspect. Generate only after the owner approves the plan (step 4).
   - `drawn`: drawn in code, only for marks the profile lists in `profile.assets.drawn_only`.
   If `profile.assets` is missing, use only what the `read_first` files say the editor puts on screen, and ask the owner before generating anything.
8. **Copy check per scene** (three short answers): (a) copied from a reference video? name the closest reference scene; only alphabet letters may be shared. (b) repeats an earlier edit in `used_objects`? (c) from THIS script: could it be dropped into another video unchanged? Any "yes" -> redesign.
9. **Person matte only when the approved surface needs it.** For one centred portrait speaker, name the allowed spill edge and put `matte: {backend: auto, fallback: plain_card}` on that placement. The room stays clipped inside the card; only the permitted person edge may leave it. If a plain card would change the meaning, use `fallback: error` and say so in the owner summary. Never plan multi-person selection or general body tracking.

Layout of `scene-plan.md`:

- **Top: owner summary**, at most 12 lines, in the owner's language, plain, no jargon: the editor, what the video is built around and why (one or two lines), then one line per scene with its output seconds.
- **Below: the detailed table**, one row per sentence: output time/frames, sentence, job, surface, what is on it, changes on which words (word index and output frame), why (rule ids from `rules` and the profile field or prose section that says so), source (with the prompt or the shelf id), copy check.
- Then: the budget count, and what you were unsure about.

**STOP.** Give the owner the summary and wait. Changes from the owner go into `scene-plan.md` first.

## Step 4 · Edit (only after the owner's yes)

1. Generate the `generated` assets with the prompts in the approved plan (or take them from the shelf), cut them out, look at each one; ask the owner for the `owner-data` items.
2. Turn the approved plan into `apply-plan.json` (`editmetry.apply-plan/v1`, `"editor": "<id>"`): `keep` = the ranges of `REC/voice/keep.json` plus the tweaks in `cut.md`, `recording.words` = `REC/words.json`, placements for the alphabet effects and for this video's new scenes (a new effect record built with `references/effect-builder.md` in the editor's look; `draft` / `this_clip_only`, set `allow` to match). Only effects with `usable: true`, or allowed through `allow`. An effect marked "not this editor's move" is never placed, not even through `allow`: it was learned from another editor or a neutral demo. Every placement names its rule (`rule`) and its words (`at_word`). Text that is meant to stay small (decoration, not for reading) gets `"decorative": true`. If a placement requests a matte, run `editclone matte prepare apply-plan.json --out REC/matte-check` first and record which backend was actually used before rendering.
   **Sound and look.** Read `profile.sound` and `profile.look` (and `footage_warnings` of `editclone brief --recording REC/raw.mov`). Add `sfx` events (`{path, at_f | {"$word": i}, gain_db}`) so their rate per 10 s, their share on joins (cuts, effect starts) and the named `events` match the editor's measured sound; effects whose record has `sound` bring theirs unless you set `"sound": false`. Add `grade` entries (`{from_f?, to_f?, exposure, contrast, saturation, temperature, highlights?}`) so the picture reaches the editor's `look.luma_mean` and saturation; a dark recording needs exposure, not a lighter overlay. Do not leave an edit silent or darker than the editor's look when the profile measured otherwise; say in the reply which footage warnings remain.
3. `editclone apply apply-plan.json --editor <id> --out OUT --draft`; fix every error it names; then render without `--draft`.
4. Look at the frames: every block change, every change of state, every cut, and every check in `profile.checks`. Compare with the approved plan; fix and render again.
5. `editclone sbs <previous version> OUT/final.mp4 --out OUT/side-by-side.mp4`.

## Step 5 · Check (before the owner sees it)

First the machine gates: `editclone gates OUT/final.mp4 [--lang <code>]` (with `OUT/apply-log.json` next to it, text placed with `"decorative": true` is exempt from the text-size rule). A failing gate (exit 1) is fixed and the edit rendered again; a `SKIPPED` gate is not a pass, name it to the owner.

Then watch `OUT/final.mp4` frame by frame (`editclone prepare` strips or extracted frames; look at every scene). For every scene object answer:

- (a) Is it copied from the editor's reference videos?
- (b) Is it a repeat of one of our earlier edits (`used_objects`)?
- (c) Did it come from THIS script? Could it be dropped into another video unchanged? Then it is decoration.
- (d) Would the editor deliver this? Go through `profile.never` and `profile.checks` one by one.

Fix, render and check again ONLY on a real violation: (a) yes; (b) yes without the owner's permission; (c) it could be dropped into another video unchanged; (d) no. Accept the object when it is not copied from the references, does not repeat an earlier object without permission, belongs to this script and passes the profile checks. Correct answers ("no" to a and b) never trigger a re-render. Only scene CONTENT is judged; the alphabet stays identical on purpose. When it passes, append one entry to the editor's `used-objects.json`: `{"video": ..., "date": "YYYY-MM-DD", "object": ..., "scenes": [...]}`, then show the owner.

## Approved object visibility

For an entrance or layer priority named in the approved scene plan, write the corresponding `visual_checks` entry (contract 26). Choose the output ROI, the actual window and the intended motion or front/back order from that plan. Run `editclone gates OUT/final.mp4 --apply-log OUT/apply-log.json --require-visual-checks` when these checks are required. Inspect the reported first failing frame and crop. Report an unavailable object trace or ambiguous pixels as incomplete.

## Reply

After step 3: the owner summary and the path of `scene-plan.md`. After step 5: the answers (a)-(d), the gate lines, the output path, each placement with its rule and words, and what differs from the approved plan and why.

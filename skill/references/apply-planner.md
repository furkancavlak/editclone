# Apply planner brief (one recording, one editor)

You edit ONE recording of the user in the style of ONE learned editor, in five steps, in this order: **1 transcript, 2 cut, 3 scene plan, (owner approves), 4 edit, 5 check, (owner sees it).** Do not merge steps. Do not start step 4 before the owner says yes to step 3; do not show the owner an edit that has not passed step 5. Never modify the raw files. Where a condition is not seen, do nothing.

## Inputs (paths are given in the task)

- The recording (video, and a separate WAV if there is one: check both are the same take, use the cleaner sound).
- The editor record `LIB/editors/<editor>/`: `neden.md` (why the editor draws what: decision rules and thinking order) and `design-language.md` (concept, simplicity, flow, motion rules) when present; else `style.md` and `rules.json`. `overrides.json` is the owner's taste; the engine applies it.
- The used-objects registry `LIB/editors/<editor>/kullanilan-nesneler.json`: the scene objects of our earlier edits (create it with an empty `edits` list if missing).
- The library effects `LIB/effects/<name>/` (`effect.json`, `notes.md`). Contracts: `docs/contracts.md` section 23.

## Step 1 · Transcript (voice chain)

1. `python -m editmetry voice prepare <recording> --out REC/voice [--lang <code>] [--script FILE]` -> `REC/voice/words.json` (every take, chunk by chunk), `map.md`, `manual-draft.json`. Do not use `measure` for the transcript: one Whisper pass over a whole recording merges retakes into one long word.
2. Read every word. Fix ASR errors against what is heard and shown: spelling, names, numbers, merged or missing words. Keep `start_s` / `end_s`; move a time only when the sound proves it. Keep every take, the failed ones too.
3. Write `REC/words.json` (`editmetry.words/v1`, same `i` order). List your fixes in `kesme.md`.

## Step 2 · Cut

1. Read `REC/voice/map.md` from start to end: islands (the same sentence twice in a row is a retake), every SUSPICIOUS spot (scans A, B, C), the automatic proposals. Copy `manual-draft.json` to `manual.json`; cut every earlier take (the last full, fluent take stays); repeats that stay on purpose go into `"deliberate"`. Unsure = not cut, listed.
2. `python -m editmetry voice manual REC/voice` (preview + repeat gate). Fix `manual.json` until the last line is `RESULT: PASSED`. Pauses are tightened by the chain to measured targets; every join sits in silence; never cut inside a word.
3. The owner listens to `REC/voice/check.html`; their sentence goes to `python -m editmetry voice apply REC/voice --sentence "Voice check: ..."` -> `REC/voice/keep.json` (`editmetry.voice-keep/v1`) and `final-words.json`.
4. Write `REC/kesme.md`: kept raw ranges (raw start-end s, output frames at 30 fps, the words), the output timeline per sentence, what was dropped and why, total output duration, the transcript fixes. `RESULT: PARTIAL` or any `SKIPPED:` line goes into `kesme.md` and to the owner.
5. **Cut <-> plan loop.** While writing step 3 you may fine-tune the cut (keep a breath so a block can settle, hide a jump cut under a transition the editor uses). Write each tweak under `## plan sonrası ayar` in `kesme.md` with the reason and the new total. You may only drop more than `keep.json` keeps, never re-add a cut take. Never redo the cut from scratch.

## Step 3 · Scene plan (then STOP)

Think in the editor's order (`neden.md` section 3 when present). Write `REC/sahne-plani.md`.

1. **Read the whole script. Write three things:** the single message, who "you" is, and **this video's single object**: the one thing the argument turns around, as the viewer sees it on their phone or desk, taken from THIS script. Test: if it could move to another video unchanged, it is decoration; choose again. Read `kullanilan-nesneler.json`: do not pick an object an earlier edit used, unless this script's idea is literally the same; then redraw it differently and say so.
2. **Mark each sentence's job:** hook, accusation ("you"), count (do the items have objects?), proof (is there a document for the number?), new name, thesis/turn, admission, question, multiplication, phone moment, call to action. A sentence with no job stays on the face.
3. **Choose the surface per sentence:** `face` (hook, admission, repeated hammer, negative mirror, item without object, call), `face + chest object` (new name, short contrast, phone moment, short verdict: the object arrives and changes state), `page` (count whose items have objects, proof screen, thesis metaphor). First 1.5 s and the last third are face; 2-3 pages per reel at most; a sentence is never split across surfaces.
4. **Build each page around the single object.** Items hang on the object. A title only if it is the items' shared predicate (title + items read as one sentence). Lines only for cause -> effect or root -> branch. An icon is the noun itself, never decoration.
5. **Write the second half of each sentence as a state change** of the object already on screen (greys out, empties, red branch, sharpens, repaired, sun dims). Never add a new object for a turn. If nothing on screen can change, do nothing.
6. **Plant and pay off:** what the hook shows comes back; what a page leaves unknown is solved; a chest object can land on the page.
7. **Budget** (`design-language.md` sections 4, 6, 7): page units <= 5 (aim 3-4), <= 3 new in the first second, then <= 1 per phrase and >= 25 frames apart, one metaphor per page, <= 9 written words per page, one camera accent per page, <= 1 hard punch per reel, every unit tied to a spoken word.
8. **Alphabet, not content.** The editor's effects are letters you may use: light leak at block changes, settle-out / push-in, the two caption sizes, word fade-in, the page world (paper, sun, ink, fonts, red for "wrong"), motion curves. Scene CONTENT seen in a reference video (a folder, a staircase line, list icons, a product, `%`/`$` glyphs, report screens) belongs to that video and is never reused. Design new content for this topic.
9. **Source every scene object (`kaynak`).** Look at what kind of thing the editor put on screen: real proof screenshots only where a claim needs real data, otherwise realistic assets (photos, glossy 3D-style logos and icons, realistic UI cards and panels), rarely flat vector shapes. For each object write one source:
   - `1 sahibin gerçek verisi`: only when the sentence claims a real number or proof (a profile, a sales report). Ask the owner for it.
   - `2 üretilen varlık`: photos, realistic UI screens (a plausible product page, an ads panel, a notification), glossy 3D-style logos and icons. First check the owner's asset shelf and reuse a fitting asset. Otherwise write the exact image prompt in the plan: the editor's look (warm, clean, cream/orange world, soft light), no text baked in unless the UI needs it (then quote it exactly), a plain or chroma-key background for cut-out, size and aspect. Generate only after the owner approves the plan (step 4).
   - `3 kodla çizim`: only abstract marks the editor also draws (a dashed path, glyphs, lines, a growth curve).
   An asset is animated with the alphabet: grey -> ink fade, settle, state changes through masks and overlays, the motion rules.
10. **Copy check per scene** ("kopya kontrolü"), three short answers: (a) copied from a reference video? name the closest reference scene; only alphabet letters may be shared. (b) repeats an earlier edit in `kullanilan-nesneler.json`? (c) from THIS script: could it be dropped into another video unchanged? Any "yes" to (a), (b) or the last question -> redesign.

Layout of `sahne-plani.md`:

- **Top: owner summary**, at most 12 lines, in the owner's language, plain, no jargon: the single object and why (one or two lines), then one line per scene, e.g. `0-2 sn yüz: ...`, `4-9 sn sayfa: ...`.
- **Below: the detailed table**, one row per sentence: output time/frames, sentence, job, surface, element/object, state changes on which words (word index and output frame), why (rule ids from `neden.md` and `design-language.md`), what stays on the face and why, kaynak (1/2/3 with the prompt or the shelf id), kopya kontrolü.
- Then: units per page, page share of the reel, what you were unsure about.

**STOP.** Give the owner the summary and wait. Changes from the owner go into `sahne-plani.md` first.

## Step 4 · Edit (only after the owner's yes)

1. Generate the `2 üretilen varlık` assets with the prompts in the approved plan (or take them from the shelf), cut them out, look at each one; ask the owner for the `1` items.
2. Turn the approved plan into `apply-plan.json` (`editmetry.apply-plan/v1`): `keep` = the ranges of `REC/voice/keep.json` plus the tweaks in `kesme.md`, `recording.words` = `REC/words.json`, placements for the alphabet effects (light leaks, settle-out / push-in, captions with text fixes) and for this video's new page and chest scenes (a new effect record built with `references/effect-builder.md` in the editor's page world; `draft` / `this_clip_only`, set `allow` to match). Every placement names its rule (`rule`) and its words (`at_word`).
3. `python -m editmetry apply apply-plan.json --out OUT --draft`; fix every error it names; then render without `--draft`.
4. Look at the frames: every block change, every state change, every cut, the punch window (no half-cut text). Compare with the approved plan; fix and render again.
5. `python -m editmetry sbs <previous version> OUT/final.mp4 --out OUT/side-by-side.mp4`.

## Step 5 · Check (before the owner sees it)

First the machine gates: `python -m editmetry gates OUT/final.mp4 [--lang <code>]`. A failing gate (exit 1) is fixed and the edit rendered again; a `SKIPPED` gate is not a pass, name it to the owner.

Watch `OUT/final.mp4` frame by frame (`python -m editmetry prepare` strips or extracted frames; look at every scene). For every scene object answer:

- (a) Is it copied from the editor's reference videos?
- (b) Is it a repeat of one of our earlier edits (`kullanilan-nesneler.json`)?
- (c) Did it come from THIS script? Could it be dropped into another video unchanged? Then it is decoration.
- (d) Would the editor deliver this?

Any "no" (or "yes" to a, b, the second part of c) -> fix, render, check again. Only scene CONTENT is judged; the concept (page world, leak, captions, motion) stays identical on purpose. When it passes, append one entry to `kullanilan-nesneler.json`: `{"video": ..., "date": "YYYY-MM-DD", "object": ..., "scenes": [...]}`, then show the owner.

## Reply

After step 3: the owner summary and the path of `sahne-plani.md`. After step 5: the answers (a)-(d), the output path, each placement with its rule and words, and what differs from the approved plan and why.

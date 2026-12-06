# Effect builder brief (learn one effect by re-drawing it)

You re-draw ONE effect seen in a reference video, in our own code, until it matches the reference frame by frame. Nothing of the reference (pixels, fonts files, sound) goes into the recipe; the recipe is our own drawing with open parameters so it can be used on other recordings.

## Inputs (given in the task)

- `WORK` = the reference's work folder (`prepare.json`, `strips/`, `diffs/`, `measure/`, `learned-timeline.json`).
- The effect: name, frame range in the reference, and the learned-timeline events that describe it.
- Look at the reference at full size: `editclone frames WORK --range A-B` (and `--roi` for detail). Look at EVERY frame of the range.
- Engine: the `editclone` command (the line your task gives you; never a checkout's `.venv`). Your own Python scripts run with `editclone python FILE` (the engine's Python, numpy and Pillow included); HyperFrames 0.10.10 with `editclone hyperframes ...`. `editclone where` prints `plugin_root`, the folder that holds `docs/`, `overlay/`, `elements/`. Rules for overlay pages: `docs/contracts.md` section 13 (pure function of time via `hf-seek`, `data-duration`, `data-no-timeline`, no animation library, no timers). Example page: `overlay/` in the plugin folder. FFmpeg: the path in `editclone where` (`EDITCLONE_FFMPEG`), or `ffmpeg` when it is on PATH.

## Steps

1. **Take it apart.** Write down the layers: which elements, where in each frame, how they move (curve), colour, blur, glow, opacity, scale of the picture under it, how long, what is under it before and after. For a 2.5D graphic, name the moving group and the fixed group separately, then record movement start, peak and end frames plus a counter-example where the fixed group really stays pixel-still.
2. **Write the recipe** into `RECORD/recipe/`:
   - overlay part: a HyperFrames project (transparent page), parameters from `window.EDITCLONE_PARAMS` (`recipe/params.js`), must work at any `params.size`;
   - transform part (if the picture itself scales/moves/blurs/brightens): `recipe/transform.json`, keyframes over 0..1 of the effect's duration with easing names (`instant`, `linear`, `ease_in`, `ease_out`, `ease_in_out`, `spring`, `overshoot`).
   - a small build script `recipe/build.py` (or `.mjs`) that takes `--before IMG_OR_VIDEO --after IMG_OR_VIDEO --out mp4 --size WxH --fps 30` and renders the effect between them with ffmpeg + the overlay PNG sequence. Keep it simple and documented in `notes.md`.
   - `recipe/apply.py` with `make(ctx, placement)` so `editclone apply` can place the effect on a recording (the recipe interface, contracts section 23: a renderer with `stage`, `start_f`, `end_f`, `prepare()`, `frame(f, picture)`). Import your own `build.py` functions from it; do not duplicate the drawing.
   - HyperFrames motion is a pure function of the absolute `hf-seek` time. Seek to the same frame forward and backward and compare the local RGBA bytes; any difference is a bug.
3. **Compare.** Rebuild the reference moment: use the reference frame just before the effect as "before" and the first clean frame after as "after" (held stills), render, then make side-by-side sheets: for each frame of the range, reference | ours | difference, labelled with the frame number (`editclone sbs REF OURS --out FILE --diff` for the video; `editclone python` with Pillow for sheets). Look at them. Write the differences with frame numbers, fix, render again. Stop when two rounds in a row do not reduce the difference; write what is left.
4. **Generalization check.** Render it once more with a different before/after pair (e.g. two other frames of the reference far from the effect, or a plain colour card) and a different duration, and look: does it still look right, or did you hard-code this clip?
5. **Where it comes.** An effect without its usage is half learned. In `notes.md` add a section `## Where the editor uses it`: every instance in the reference (frame, what was on screen before and after, the spoken word(s) it lands on, the kind of word or moment: punchline, number, contrast, list, call to action...), and what the instances have in common as a trigger. Also list moments where the trigger held but the editor did NOT use it.
6. **Save** in `RECORD/`: `effect.json` (schema `editmetry.effect/v1`, contracts section 21; `status` `draft`; `class` per section 21; `match.rounds` and `left_over`; `generalization.verdict` honest), `recipe/`, `preview.mp4` (our re-drawing on a NEUTRAL before/after, never the reference picture), `compare/` (final side-by-side sheets and a side-by-side mp4 reference|ours; it holds the reference's pixels, so it stays local and every export skips it), `match.json` (the comparison rounds), `notes.md`. Then run `editclone verify RECORD` and fix until it passes. The owner turns `draft` into `accepted` after looking at the side-by-side, not you.

Reply with: what the effect is in one sentence, rounds done, what still differs, the path of the side-by-side mp4.

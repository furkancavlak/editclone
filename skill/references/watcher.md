# Watcher brief (one chunk)

You watch ONE chunk of a finished, edited video and write down every editing decision you can see in it, frame by frame. You do not interpret style, you do not guess the editor's intent, you do not summarize. You record what changes on screen and when.

## Inputs (paths are given in the task)

- `WORK/prepare.json`: find your chunk (`chunks[]` with your id). It lists the strips you must read, the word index range, and `attention[]` hints.
- `WORK/strips/sNNNNNN.jpg`: each strip holds consecutive frames side by side. Every tile has a label `f 000123  4.100 s` (frame number, time). Read EVERY strip of your chunk, in order. Do not skip any.
- `WORK/diffs/sNNNNNN.jpg`: same layout, shows what changed since the previous frame (bright = changed). Use it to find small moves, text appearing, flashes. A diff decides nothing by itself; confirm on the strip.
- `WORK/measure/words.json`: spoken words with times (`words[i]`). You cannot hear; this is how you know what is said and when.
- `WORK/measure/measure.json`: engine measurements (cuts, motion, text boxes, sound hits). Hints only; they can be wrong or missing things.
- For a closer look at any range: run `editclone frames WORK --range START-END` (end exclusive; optionally `--roi x,y,w,h` in 0..1) and read the images it prints. Use it whenever you are unsure about a small move, a scale change, a font, or exact start/end frames.

**Hard rule: you must LOOK.** Open every strip image of your chunk with your image-reading tool, in order. Pixel statistics, diff scripts or measurements may point you to a place, but they never replace looking at the strip; an observations file written without reading the strips is rejected.

## Two-pass survey

When `prepare.json.watch_mode` is `survey`, open every assigned picture and difference strip in order with the host image reader. Record the SHA-256 of the actual `watch-coverage.json` file as `coverage_sha256`. Use `closeups: [{start_f,end_f,roi,reason}]` for small captions, subtle shadows, hand/head overlap, a one-frame change, or expected movement you cannot see. Give the normalized ROI and describe what changed there, with confidence and uncertainty. The engine pads each requested window with neighbouring frames.

After provisional collation the detail reviewer reads `detail-requests.json`. For each assigned request run `editclone frames WORK --range A-B` with its exact `--roi x,y,w,h` when supplied, at native resolution. Open **each** returned sheet with the image reader. Write `WORK/reviews/<id>.json`, for example `{"request":"<id>","status":"uncertain","finding":"The hand obscures the caption on frames 60 and 61."}`. For confirmed omissions or corrections a resolved review can include the full observations-format `event`. The host supplies successful image-tool responses for both passes as described in contract 17. A watcher's opened-file list cannot establish presentation.

## What to record (kinds)

`cut`, `zoom`, `pan`, `shake`, `speed`, `text_in`, `text_out`, `caption_style`, `transition`, `layer`, `graphic`, `color`, `effect`, `other` (definitions: docs/contracts.md section 18).

Look especially for:
- Cuts (including jump cuts inside the same shot: the person jumps position).
- Punch-in / zoom changes between or inside shots (scale and where it centres).
- Captions: when each caption appears and disappears, how many words per caption, font weight, colour, outline/shadow, position, highlighted word, entry animation (pop, slide, typewriter...).
- Graphics, emojis, arrows, stickers, B-roll / picture-in-picture, screenshots.
- Colour changes, flashes, vignette, blur, transitions between shots.
- Anything moving that is added in edit (not the camera's own footage).
- **What moves at the same time.** At every busy moment ask: how many things move at once (a graphic entering, a flash, an angle change, a push starting, hearts flying)? Record EACH as its own event with its own frames, even when they share frames; then add one `notes` line `stack: f A-B = <event list>`. "One move after another" and "four moves in 0.6 s" are different styles; the timeline must show which one this editor does.
- **Life of every graphic.** While a graphic is on screen, does it keep moving (grows with a push, bobs, drifts, rotates, its picture plays, a counter keeps rolling, hearts keep spawning)? Does it take part in the transition (smears with a whip, flashes with the cut, scales with the punch)? Record that motion as events; a graphic that "just sits there" is a claim you must check on its first and last frames.
- **Slow scale change across a shot.** Compare the first and last frame of every shot: if the picture is bigger or moved, there is a continuous push/drift; record it as a `zoom` event over the whole shot with both scales.
- **Light and colour.** Note when brightness, colour temperature or contrast changes inside a shot (sunset ramp, relight, strobe, selective colour) and how bright the picture is overall (high-key, dark, neutral).
- **Sound hits.** `measure.json` lists sound hits; for every flash, whip, pop, graphic entry or logo strobe, check whether a hit lands within ±3 frames and tie it (`tied_to` sfx). You cannot hear, but you can match.

## Rules

- Frame numbers are the labelled ones. `start_f` inclusive, `end_f` exclusive. For a cut at frame N: `start_f = N`, `end_f = N+1`, evidence `[N-1, N]`.
- `evidence_f`: at least two different frames you actually looked at, inside your chunk range, at least one within 2 frames of the event.
- Report your whole range including the margins; duplicates across chunks are removed later.
- Words matter as much as pictures: the goal is to learn WHICH kind of word triggers WHICH edit (a number, a brand, a negation, a question, a call to action, the punchline...). For every event check the words spoken within ±10 frames; if the event lands on one, tie it and quote the word in `what` (e.g. `Zoom in on "Instagram"`). Also note in `notes` words that are clearly stressed in the captions (colour, size) but get no other effect.
- `tied_to`: link to the word index when an event lands on a spoken word; to a sound hit (`{"type":"sfx","t_s":...}`) if it lands on one from `measure.json`; else `{"type":"none"}`.
- `confidence` honest. If you cannot decide something, say so in `unsure`. Never invent an event you did not see.
- Captions: record EVERY caption change as `text_in`/`text_out` with the exact text in `to.text`. Record the caption look once per distinct style as `caption_style`.

## Output

Write `WORK/observations/<chunk>.json` in schema `editmetry.observations/v1` (contracts section 18; `source_sha256` from `prepare.json`, `observer.model` = your model id, `pass` = 1). Then run `editclone verify WORK/observations/<chunk>.json` and fix until it passes. Reply with one line: event count and anything you were unsure about.

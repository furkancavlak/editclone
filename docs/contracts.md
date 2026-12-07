# Contracts

Binding for every module. The JSON Schemas in `schemas/` are the machine-checked part; this file explains meaning and rules the schemas cannot express. Only the maintainer edits this file and `schemas/`.

## 0. Product (direction since 2026-12-03)

EditClone is a **learning library**. It learns two kinds of things from finished videos and keeps each in its own shelf:

1. **An editor's style**, from one or more finished videos of that editor. More footage, better style.
2. **A single effect**, from a 10 to 15 second clip.

What was learned is then **applied** to the user's own recording. Learning is done by AI agents that look at **every frame**; the engine prepares what they look at, checks what they write and renders the result. Sections 16 to 22 define the learning side. Sections 1 to 15 define the apply side and the measuring tools; the measurements are now the agents' map and cross-check, not the product's centre. The style card (section 5) and the eight measures (section 8) stay as a numeric summary.

Words used everywhere: **reference** is the finished video whose editing we want to copy. **recording** is the user's own uncut footage.

## 1. Pipeline (apply side)

```
reference.mp4 ── measure ──▶ measure.json ── card ──▶ style-card.json ─┐
raw.mp4 ─────── measure ──▶ measure.json + words.json ────────────────┤
                                                                       ▼
                                             plan (model or --auto) ─▶ edit-plan.json ── validate
                                                                       ▼
                                                        render ─▶ final.mp4, captions.srt, render-log.json
                                                                       ▼
                                   check (measures final.mp4 with the same code) ─▶ quality-report.json
                                                                       ▼
                                                              view ─▶ report.html
```

The model (or the rule-based planner) chooses words and meanings. The engine computes every second and every frame. Nothing downstream of `validate` guesses.

## 2. Units and conventions

- **Frames**: output is 30 fps. `*_f` fields are integer frame numbers at the fps of the file they describe; `end_f` is exclusive. For a measured source video, frames are numbered after conversion to constant frame rate at the source's nominal fps (`source.fps`).
- **Seconds**: `*_s` fields are floats in seconds, rounded to 3 decimals. Seconds are derived; where both exist, frames win.
- **Normalized boxes**: `box_norm` is `[x, y, w, h]`, each 0..1 of frame width/height, origin top-left.
- **Confidence**: `conf` (inside lists) or `confidence` (inside objects) is 0..1. 0 means "not measured".
- **Scale**: zoom scale 1.0 means the full frame; 1.12 means 12% tighter.
- **Loudness**: LUFS integrated, true peak in dBTP.
- **Ids**: lower-case ASCII, `[a-z0-9_]+`. Element ids are fixed in section 9.
- **Text encoding**: UTF-8 without BOM everywhere. JSON is written with `ensure_ascii=False`, 1-space indent, keys in the order the schema lists them.
- **Paths inside files**: `source.path` is absolute as given by the user. Files that are meant to be shared (`style-card.json`) never contain a path.
- **Determinism**: same inputs and tool versions give byte-identical JSON, except fields named `created` or `wall_s`.
- Every file carries `"schema": "<name>/v1"` as its first key.
- Schema ids start with `editmetry.` (`editmetry.timeline/v1`, ...): they keep the project's first name on purpose, because every record already written (libraries, plans, voice folders) carries them. Settings under the first name (`EDITMETRY_*`) are still read when the `EDITCLONE_*` one is not set, and the engine also sets `EDITMETRY_REPO` for recipes written before the rename.

## 3. Commands

`python -m editclone <command>`; the argument surface is fixed in `src/editclone/cli.py`. Each command is `main(args: argparse.Namespace) -> int` in the module listed there.

| Command | Module | Reads | Writes |
|---|---|---|---|
| `doctor [--json] [--library PATH]` | `editclone.doctor` | system | one line per check (Python packages incl. Pillow, FFmpeg filters and libx264, Node and HyperFrames, speech and OCR models, GPU, label font, library and recipe default paths, free disk): `OK`, `WARN` or `MISSING` with the command that fixes it; exit 0 when nothing required is missing, else 1. Never installs or downloads |
| `measure <video> --out DIR [--lang] [--no-speech]` | `editclone.measure.bundle` | video | `DIR/measure.json`, `DIR/words.json` |
| `card <measure.json> --out FILE [--name]` | `editclone.card.build` | measure | style card |
| `plan <raw measure.json> <style-card.json> --out FILE --auto [--target-seconds]` | `editclone.plan.auto` | measure, words, card | edit plan |
| `validate <edit-plan.json>` | `editclone.plan.validate` | plan (+ the words file it names) | error list on stdout; exit 0 valid, 1 invalid |
| `render <edit-plan.json> --out DIR [--no-overlay] [--draft]` | `editclone.render.compose` | plan, raw video | `DIR/final.mp4`, `DIR/captions.srt`, `DIR/render-log.json` |
| `check <DIR> --ref <measure.json>` | `editclone.check.report` | `DIR/final.mp4`, reference measure | `DIR/out-measure/measure.json`, `DIR/quality-report.json` |
| `view <DIR> [--open]` | `editclone.view.build` (not built yet: exit 2) | everything in DIR | `DIR/report.html` |
| `run <reference> <raw> --out DIR` | `editclone.pipeline` (not built yet: exit 2) | two videos | all of the above under DIR |
| `prepare <video> --out DIR [--lang] [--chunk-seconds] [--frame-width] [--no-speech]` | `editclone.learn.prepare` | reference video or clip | work folder (section 17) |
| `frames <DIR> --range A-B [--roi x,y,w,h] [--width N]` | `editclone.learn.frames` | work folder | full-size frames under `DIR/zoom/`, paths on stdout |
| `collate <DIR> [--out FILE]` | `editclone.learn.collate` | `DIR/observations/c*.json`, measure | `DIR/learned-timeline.json` (section 19) |
| `verify <file or record dir> [--prepare DIR]` | `editclone.learn.verify` | any learning file or library record | error list on stdout; exit 0 valid, 1 invalid |
| `library list [--json]` · `library check [<record dir or library>]` · `library export <record dir> --out DIR` | `editclone.library.store` | library (section 20) | listing; error list (no folder = the whole library); a shareable copy without `evidence/` and `compare/` |
| `apply <apply-plan.json> --out DIR [--library PATH] [--editor ID] [--draft]` | `editclone.apply.compose` | apply plan, recording, library | `DIR/final.mp4`, `DIR/apply-log.json`, `DIR/work/` (section 23); `--editor` must equal the plan's `editor` and must exist in the library |
| `sbs <A> <B> --out FILE [--labels A,B] [--diff] [--range A-B] [--font FILE]` | `editclone.apply.sbs` | two videos | side-by-side video with labels and frame numbers (section 23) |
| `brief --editor ID [--library PATH] [--out FILE] [--json]` | `editclone.library.profile` | one editor record | `editmetry.planner-inputs/v1` (section 24); exit 2 when the editor does not exist (the message lists the ones that do) |
| `voice prepare <recording>... --out DIR [--lang] [--script FILE] [--denoise] [--fast] [--fresh]` · `voice manual DIR [--list FILE \| --draft] [--fast]` · `voice apply DIR [--choices FILE \| --sentence S] [--fast]` | `editclone.voice.steps` | recording(s) | section 25; last line `RESULT: READY \| PASSED \| FAILED \| PARTIAL \| ERROR`, exit 0 / 1 / 2 |
| `gates <video> [--lufs -14] [--tolerance 1] [--expected-seconds S] [--ocr-frames 8] [--min-height 48] [--min-text-px 30] [--apply-log FILE] [--lang] [--report FILE] [--skip A,B] [--allow-skipped]` | `editclone.gates.run` | a finished video | `editmetry.gates-report/v1` (section 26); last line `RESULT: PASSED \| FAILED \| INCOMPLETE` |
| `matte prepare <apply-plan.json> --out DIR [--backend auto\|modnet\|mediapipe] [--device auto\|cpu\|cuda]` | `editclone.matte.prepare` | apply plan, recording, local model weights | `DIR/matte.json`, `DIR/masks/*.png` (section 27); never downloads |

Every learning command accepts `--library PATH` where it touches the library.

Exit codes: 0 success; 1 the command ran and the answer is negative (invalid plan, failed doctor); 2 usage error, missing input, or command not built. Errors go to stderr as one line, English first then Turkish after ` / `. No traceback for expected failures (missing file, no speech found, ffmpeg missing).

Layout of an output folder produced by `run`:

```
DIR/ref/measure.json            DIR/raw/measure.json  DIR/raw/words.json
DIR/style-card.json             DIR/edit-plan.json
DIR/final.mp4  DIR/captions.srt  DIR/render-log.json
DIR/out-measure/measure.json    DIR/quality-report.json   DIR/report.html
```

## 4. measure.json (`editmetry.measure/v1`)

Produced by the same code for the reference, the raw footage and the rendered output. That is the point: one ruler.

- `source`: `path`, `sha256`, `duration_s`, `fps`, `width`, `height`, `frames`, `has_audio`.
- `shots[]`: `i`, `start_f`, `end_f`, `conf`. Shots tile the video with no gaps: the first starts at 0, the last ends at `source.frames`.
- `motion[]`: camera-like scale changes inside a shot: `shot`, `kind` (`punch_in` fast, at most 15 frames; `slow_push` longer; `pull_out`; `pan`), `scale_from`, `scale_to`, `start_f`, `end_f`, `conf`. Static shots have no entry. `pan` uses scale 1.0 for both and is reported only when clear.
- `text[]`: on-screen text runs: `start_f`, `end_f`, `box_norm`, `kind` (`caption` lower half and changing with speech; `title` anything else large; `other`), `conf`. Text content is not required (`text` optional string).
- `speech`: `language`, `wps` (words per second over spoken time), `silences[]` (`start_s`, `end_s`, at least 0.15 s), `spoken_s`. `null` when the video has no usable speech.
- `words_file`: file name of the word list next to this file (`"words.json"`) or `null`.
- `audio`: `lufs_i`, `true_peak_db`, `onsets_s[]`, `sfx_candidates[]` (`t_s`, `strength` 0..1: short broadband hits that are not speech), `music_ratio` (0..1 share of the duration with music under it; 0 with `conf` 0 if not measured). `null` when there is no audio stream.
- `caption_groups[]`: text runs of kind `caption` matched to words: `start_f`, `end_f`, `n_words`, `conf`. May be empty.
- `method`: tool names and versions used (`{"shots": "scenedetect 0.7.3 adaptive", ...}`).
- `warnings[]`: `{code, message}`. Codes: `no_speech`, `music_over_speech`, `variable_frame_rate`, `low_resolution`, `landscape`, `short_video`, `no_audio`.

### words.json (`editmetry.words/v1`)

`{schema, source_sha256, language, model, words: [{i, text, start_s, end_s, prob}]}`. `i` counts from 0 without gaps. `text` is the word as spoken, trimmed, punctuation kept at the end of the word. Zero-length and overlapping words are repaired before writing: `start_s < end_s`, `words[i].end_s <= words[i+1].start_s`.

## 5. style-card.json (`editmetry.style-card/v1`)

A portable description of an editing language. It holds numbers and rules, never the reference's pictures, sound, fonts or text.

- `name` (neutral, e.g. `fast-challenge-v1`), `source` (`sha256`, `duration_s` only), `created`.
- Every measured value is an object `{value, n, confidence, method}`: `n` is how many observations stand behind it. A thing seen once is not a rule: it goes to `examples[]`, not to `rules`.
- `pacing`: `cuts_per_10s`, `shot_len_s` (`value` = median, plus `p10`, `p90`), `speech_gap_p90_s`, `wps`.
- `motion`: `zooms_per_10s`, `zoom_scale` (median `scale_to`), `punch_in_frames` (median length), `slow_push_share` (0..1).
- `captions`: `present` (bool), `words_per_group` (median), `coverage` (share of spoken time with a caption on screen), `box_norm` (median box), `active_word` (bool or null when unknown), `case` (`upper`, `mixed` or null).
- `sound`: `sfx_per_10s`, `sfx_on_cut_share` (share of cuts with a hit within 80 ms), `music_ratio`, `lufs_i`.
- `structure`: `hook_window_s` (suggestion), `sections[]` optional. Everything here is a suggestion and is marked so in the UI.
- `transfer`: how to carry the style to other footage: `tempo_factor_min` 0.70, `tempo_factor_max` 1.40, `notes[]`.
- `examples[]`: `{t_s, kind, note}` single observations worth showing.

## 6. edit-plan.json (`editmetry.edit-plan/v1`)

- `source`: `raw_path`, `raw_sha256`, `words_file` (path, absolute or relative to the plan file), `style_card` (name), `planner` (`auto` or `model`).
- `output`: `width` 1080, `height` 1920, `fps` 30, `target_s` (optional).
- `segments[]`: the spine. Ordered pieces of the raw footage that make the output, each `{id, from, to, reason, suggestion}` where `from` and `to` are **anchors**. Segments do not overlap in the raw footage and are in output order (reordering is allowed: `from` of a later segment may be earlier in the raw footage).
- `events[]`: things that happen on top of the spine: `{id, track, at, until, action, style_rule, reason, confidence, suggestion}`.
  - `track`: one of `video.transform`, `video.overlay`, `text.caption`, `text.graphic`, `audio.music`, `audio.sfx`.
  - `at`, `until`: anchors. `until` may be omitted for instant events (`sfx_hit`).
  - `action`: `{type: <element id>, ...parameters of that element}`.
  - `style_rule`: dotted path of the style card value that motivated it (`motion.zoom_scale`) or `null`.
  - `suggestion`: true when the choice is a judgement about meaning (hook, payoff, which take is better).

### Anchors

```json
{"w": 41, "edge": "start", "text": "editöre"}
{"w": 41, "edge": "end", "text": "editöre", "offset_f": 2}
```

`w` is the index in `words.json`; `edge` chooses the word's start or end; `text` must equal that word's text ignoring case and trailing punctuation; `offset_f` (optional, -15..15) shifts by output frames. Anchors are the only way a plan refers to time. A plan with raw seconds is invalid.

### What `validate` checks (each failure is one line: `events[3].at: ...`)

1. Schema.
2. Every anchor resolves: index exists, text matches.
3. Segments: `from` before `to`; no overlap in the raw footage; a segment never starts or ends inside a word; total length at least 3 s.
4. Events lie inside the spine: an event's anchors resolve to output frames that exist after the cut; an event that falls into removed material is an error.
5. Every `action.type` is an element id with a file in `elements/` and its parameters satisfy that element's schema.
6. Layer budget: at any output frame at most one main event (`video.transform` or `video.overlay` or `text.graphic`), one support layer, and captions. More is an error naming the frame.
7. Monotony guards: zooms at a fixed interval (three or more with equal spacing ±2 frames), an effect on every word, the same sound on every cut. Each is an error.
8. Cooldowns and maximum counts from each element's file.

### Compilation (frames)

`plan.compile` turns a valid plan into a frame-exact timeline: each segment becomes `[raw_start_f, raw_end_f)` at the raw fps and `[out_start_f, out_end_f)` at 30 fps; cuts snap to the nearest silence edge within the word gap, never inside a word; 30 ms audio fades at every cut. The compiled timeline is written into `render-log.json`.

## 7. quality-report.json (`editmetry.quality-report/v1`)

- `gates[]`: the eight hard gates, each `{id, status: pass|fail|skip, evidence}`. Ids: `file_integrity`, `black_or_frozen`, `plan_coverage`, `audio_levels`, `caption_timing`, `safe_area`, `face_overlap`, `av_sync`.
- `metrics[]`: the eight measures, each `{id, ref, out, tolerance, in_range, unit, confidence}`. Ids and definitions in section 8.
- `in_range_count`, `metric_count`.
- `controls`: `self` (reference against itself: must be 8 of 8), `reencode` (reference against a re-encoded copy: must be 8 of 8, and its deviations set the tolerances), `degraded` (a deliberately bad cut: the expected measures must drop), `ablation[]` (one feature removed: only its measures may drop). Each `{ran, passed, detail}`.
- `notes[]`: `{t_s, issue, evidence_frame, confidence, fix, suggestion}`.
- `fix_rounds`: 0..2.

There is no total similarity percentage anywhere.

## 8. The eight measures

All computed by `check.compare.metrics(measure) -> dict[id, value]` from a `measure.json` alone.

| id | Definition | Unit |
|---|---|---|
| `cuts_per_10s` | (shots − 1) / duration × 10 | 1/10 s |
| `shot_len_median` | median shot length | s |
| `zooms_per_10s` | motion entries of kind `punch_in`, `slow_push`, `pull_out` / duration × 10 | 1/10 s |
| `zoom_scale_median` | median of max(scale_from, scale_to) over those entries; `null` if none | × |
| `caption_words_per_group` | median `n_words` over `caption_groups`; `null` if none | words |
| `caption_coverage` | caption time ∩ spoken time / spoken time | 0..1 |
| `sfx_per_10s` | `sfx_candidates` with strength ≥ 0.5 / duration × 10 | 1/10 s |
| `speech_gap_p90` | 90th percentile of gaps between consecutive words inside spoken stretches | s |

Tolerance for each measure is three times the absolute deviation seen in the `reencode` control, with these floors: 0.3, 0.2 s, 0.3, 0.02, 0.4, 0.05, 0.3, 0.05 s. A `null` on one side and a value on the other is out of range.

**Not measured is not in range.** A measure that is `null` on both sides (nothing to measure: no speech, no captions) is also out of range: two missing values are not evidence that the edit matches. `check` prints how many measures were not measured, and a hard gate that nothing measures yet stays `skip` and is printed as not checked; `check` fills `file_integrity`, `black_or_frozen`, `audio_levels` and `av_sync` from `editclone gates` (section 26).

## 9. Elements

One file per element: `elements/<id>.json` (`editmetry.element/v1`): `id`, `version`, `summary`, `track`, `trigger` (when the planner may use it), `params` (JSON Schema of `action` parameters), `timing` (`min_f`, `max_f`), `cooldown_f`, `max_per_minute`, `renderer` (`base` ffmpeg, `overlay` HyperFrames, `audio`), `fallback` (what happens when the renderer cannot do it: usually `skip`), `license`, `verify` (which measure or gate proves it rendered).

Ids, in order of delivery:

- First 17: `hard_cut`, `jump_cut`, `caption_chunks`, `punch_in`, `hook_marker`, `music_duck`, `sfx_hit`, `slow_push`, `caption_active_word`, `title_card`, `j_cut`, `l_cut`, `progress_bar`, `counter`, `word_pop`, `pointer_marks`, `pip_split`.
- Next 10: `face_crop`, `broll_user`, `lower_third`, `payoff_loop`, `color_match`, `magnifier`, `device_frame`, `speed_ramp_freeze`, `flash_transition`, `speech_clean`.
- Last 3: `text_behind`, `parallax_25d`, `chart_anim`.

`hard_cut` and `jump_cut` are expressed by the spine (`segments`), not by events.

## 10. Module interfaces (Python)

Signatures other modules may rely on. Everything else is private.

```python
# measure
measure.shots.detect(video: Path, info: dict) -> list[dict]                    # shots[]
measure.motion.detect(video: Path, shots: list[dict], info: dict) -> list[dict] # motion[]
measure.text.detect(video: Path, shots: list[dict], info: dict) -> list[dict]   # text[]
measure.speech.transcribe(video: Path, lang: str = "auto") -> dict | None      # {"language", "model", "words": [...]} or None
measure.audio.analyze(video: Path) -> dict | None                              # audio{}
measure.bundle.measure(video: Path, out_dir: Path, lang: str = "auto", speech: bool = True) -> Path  # writes measure.json (+ words.json)

# card and check
card.build.build_card(measure: dict, name: str | None = None) -> dict
check.compare.metrics(measure: dict) -> dict[str, float | None]
check.compare.compare(ref: dict, out: dict, tolerances: dict[str, float]) -> list[dict]   # metrics[]
check.controls.run_controls(ref_video: Path, ref_measure: dict, work_dir: Path) -> dict   # controls{} + tolerances

# plan
plan.anchors.resolve(anchor: dict, words: list[dict]) -> float                 # seconds in the raw footage
plan.validate.validate(plan: dict, words: list[dict]) -> list[str]             # empty list = valid
plan.compile.compile(plan: dict, words: list[dict], raw_info: dict) -> dict    # frame-exact timeline
plan.auto.auto_plan(raw_measure: dict, words: list[dict], card: dict, target_s: float | None = None) -> dict

# render
render.base.render_base(timeline: dict, raw_video: Path, out_dir: Path, draft: bool = False) -> Path      # video without graphics
render.audio.render_audio(timeline: dict, raw_video: Path, out_dir: Path) -> Path                          # mixed, -14 LUFS
render.overlay.render_overlay(timeline: dict, words: list[dict], out_dir: Path) -> list[dict]              # [{start_f, end_f, path}] transparent pieces
render.compose.render(plan_path: Path, out_dir: Path, overlay: bool = True, draft: bool = False) -> Path   # final.mp4

# view
view.build.build_report(out_dir: Path) -> Path                                 # report.html
```

`info` is `source{}` from section 4. All functions raise `editclone.proc.ProcError` or `editclone.proc.ToolMissing` for external failures and `ValueError` with a clear message for bad input; they do not print.

## 11. Local servers

Any local HTTP server that feeds frames or assets to a renderer page listens with a queue of at least 128 and retries on the page side wait before retrying. (A default queue of 5 overflows when several renderer pages load at once.)

## 12. Clarifications

- `events[].action` is `{type, ...parameters}`: the schema leaves the object open; `validate` checks the parameters against `elements/<type>.json` `params`.
- Element `track` is one of the six event tracks or `spine` (for `hard_cut` and `jump_cut`).
- `style-card.structure.sections[]` items are free-form objects in v1 (`{label, start_s, end_s, note}` recommended). `hook_window_s` uses the measured-value form.
- `audio.lufs_i`, `true_peak_db` and `music_ratio` are plain numbers.
- Schemas are checked through `editclone.schema.errors(obj, name)`; every writer validates its own output before saving and every reader validates what it loads.

## 13. Decisions from experiments

**Graphics layer (HyperFrames 0.10.10).**
- The intermediate format is an RGBA PNG sequence. WebM with alpha is not used in the default path.
- The overlay page uses no animation library. It listens for HyperFrames' `hf-seek` event and draws the frame for `event.detail.time` with a pure function of time; the root element carries `data-duration` and `data-no-timeline`. No timers, no `requestAnimationFrame` clock.
- Render: `node node_modules/hyperframes/bin/hyperframes.mjs render <project> --format png-sequence --output <dir> --fps 30 --quality looks --workers auto [--start S --end E]`. Partial renders are frame-exact, so only the time ranges that carry graphics are rendered and each range is cached by content key.
- Composite: `-framerate 30 -start_number 1 -i <dir>/frame_%06d.png` with `overlay=format=rgb` (and `-itsoffset` for a range that starts later).
- Cost seen: 300 frames at 1080x1920 took about 17 s. Captions are on screen most of the time, so the overlay is the slowest stage; cache per caption group and render ranges, not the whole film.
- Fonts: system fonts only until a bundled open-licensed font is chosen. The page must name a fallback chain and Turkish letters (ç ğ ı İ ö ş ü) must render.

**Word timing (faster-whisper).**
- Model `large-v3-turbo`, language given or detected, `word_timestamps=True`, `vad_filter=True`, temperature 0, beam size 5, `condition_on_previous_text=False`, `local_files_only=True`. Repeat runs are identical.
- Cuts are placed 2 output frames before a word's start and never inside a word.
- GPU is used when CTranslate2 can load CUDA; otherwise CPU `int8` (about 15 s per minute of audio on the test machine). `doctor` reports which one is active. The library never downloads a model by itself.

**Fixture.** `tests/fixtures/make_fixture.py` builds five variants with exact truth files (`editmetry.fixture-truth/v1`). Its captions sit on flat dark bands, which is easier than real footage; text detection is also judged on real videos.

## 14. Timeline (`editmetry.timeline/v1`)

What `plan.compile.compile` returns and every renderer consumes. Everything is already in frames; renderers do no planning.

```json
{
  "schema": "editmetry.timeline/v1",
  "raw": {"path": "...", "sha256": "...", "fps": 30.0, "width": 1920, "height": 1080, "frames": 5400, "has_audio": true},
  "output": {"width": 1080, "height": 1920, "fps": 30, "frames": 1080},
  "crop": {"mode": "center", "x_norm": 0.5},
  "segments": [{"id": "s1", "raw_start_s": 12.4, "raw_end_s": 15.933, "out_start_f": 0, "out_end_f": 106}],
  "events": [{"id": "e1", "track": "video.transform", "type": "punch_in", "out_start_f": 30, "out_end_f": 106, "params": {"scale": 1.12, "ramp_f": 6, "anchor_norm": [0.5, 0.42]}, "suggestion": false}],
  "captions": [{"out_start_f": 0, "out_end_f": 24, "style": {"case": "upper", "y_norm": 0.72, "active_word": true, "active_color": "#FFE14A"},
                "words": [{"w": 41, "text": "editöre", "out_start_f": 0, "out_end_f": 11}]}]
}
```

- Segments tile the output: the first `out_start_f` is 0, each starts where the previous ends, the last ends at `output.frames`. `raw_end_s − raw_start_s` equals the segment's output length divided by 30, to within half a frame.
- `crop` turns the raw picture into 9:16: `center` crops around `x_norm` of the raw width (0.5 by default); a raw video that is already 9:16 is only scaled.
- `events` hold everything except captions, with element parameters already filled with defaults. Events never cross the end of the output.
- `captions` are the expansion of `caption_chunks` (and `caption_active_word`) events: one entry per group on screen, with each word's own frame range (for the active-word highlight). Groups never overlap and never straddle a cut.
- Audio: every segment boundary gets a 30 ms fade out and in (15 ms each side). The final mix is normalized to −14 LUFS with true peak ≤ −1 dBTP.

## 15. Parameters of the first elements

| Element | Track | Parameters (defaults) | Timing rules |
|---|---|---|---|
| `hard_cut` | spine | none | a boundary between two segments that are not adjacent in the raw footage |
| `jump_cut` | spine | none | a boundary that removes a pause or a repeated take inside one stretch of speech |
| `punch_in` | video.transform | `scale` 1.02..1.5 (style card's `motion.zoom_scale`, else 1.12), `ramp_f` 3..15 (6), `anchor_norm` [x, y] ([0.5, 0.42]) | starts on a word; scale ramps up in `ramp_f` frames, holds, and resets at `until` (normally the next cut); cooldown 45 frames; at most 12 per minute |
| `slow_push` | video.transform | `scale` 1.02..1.2 (1.06), `anchor_norm` ([0.5, 0.42]) | linear from `at` to `until`; at least 30 frames; cooldown 60 frames; at most 6 per minute |
| `caption_chunks` | text.caption | `max_words` 1..5 (style card's `captions.words_per_group` rounded, else 3), `y_norm` 0..1 (0.72), `case` `upper` or `mixed` (`upper`) | covers a range of words; groups break at pauses longer than 0.3 s and at cuts; a group stays on screen at least 8 frames |
| `caption_active_word` | text.caption | `color` hex (`#FFE14A`) | modifies the caption groups inside its range: the word being spoken takes this color |

Two `video.transform` events never overlap. Safe area for captions and graphics: x 0.06..0.94, y 0.10..0.80 of the output frame.

## 16. Learning flow

```
reference video(s) ── prepare ──▶ work folder: every frame as strips, difference strips, overview, chunks
     ├─ watcher agent per chunk ──▶ observations/cNN.json ── verify
     ├─ collate ──▶ learned-timeline.json (+ cross-check against measure.json)
     └─ interpreter agents ──▶ library/editors/<name>/  editor.json, style.md, rules.json, timeline/<sha>.json

10-15 s clip ── prepare ──▶ work folder ── analyst agent ──▶ recipe ── render ── compare (rounds) ── generalization test
     └──▶ library/effects/<name>/  effect.json, recipe/, preview.mp4, match.json, notes.md

recording ── measure ──▶ plan (agent reading rules.json and style.md, or --auto) ── validate ── render ── check
```

- **No frame is dropped.** Everything a watcher is given contains every frame of its range. Measurements point at places worth a closer look; they never remove frames.
- The engine never calls a model. Agents read images and JSON the engine wrote, and write JSON the engine verifies.
- Frame numbers in all learning files are frames of the reference (section 2: constant frame rate at the nominal fps, 0-based, `end_f` exclusive).
- Nothing of the reference (pixels, sound, music, fonts) is stored in a library record that can be shared. Records hold descriptions, rules and our own re-drawn recipes. Evidence images stay in `evidence/` and comparison sheets in `compare/` on the user's disk; both hold the reference's pixels and are skipped by every check that reads a record and by every export (`library export`, and any future share path).
- A watcher cannot hear. Sound reaches agents as words, sound-hit times and strengths, and music ranges from `measure.json`. Which track or which sound file was used cannot be learned; where sound sits and how strong it is can.

## 17. Work folder (`editmetry.prepare/v1`)

`prepare(video: Path, out_dir: Path, lang: str = "auto", chunk_s: float = 8.0, frame_w: int | None = None, speech: bool = True, watch_mode: str = "standard") -> Path` writes:

```
DIR/prepare.json
DIR/measure/measure.json   DIR/measure/words.json    same code as `measure` (section 4)
DIR/strips/s000001.jpg ...                            every frame, in order
DIR/diffs/s000001.jpg ...                             same tiling: what changed since the previous frame
DIR/overview/o0001.jpg ...                            every frame again, small
DIR/observations/                                     empty; watchers write cNN.json here
DIR/zoom/                                             written on demand by `frames`
```

```json
{
  "schema": "editmetry.prepare/v1",
  "source": {"path": "...", "sha256": "...", "fps": 30.0, "width": 1080, "height": 1920, "frames": 1800, "duration_s": 60.0, "has_audio": true},
  "layout": {"cols": 4, "rows": 1, "tile_w": 384, "tile_h": 682, "label_h": 36, "strip_w": 1536, "strip_h": 718, "jpeg_quality": 90,
             "overview": {"tile_w": 96, "tile_h": 170, "label_h": 14, "cols": 16, "rows": 8}},
  "strips": [{"id": "s000001", "start_f": 0, "end_f": 4, "image": "strips/s000001.jpg", "diff": "diffs/s000001.jpg"}],
  "overview": [{"id": "o0001", "start_f": 0, "end_f": 128, "image": "overview/o0001.jpg"}],
  "chunks": [{"id": "c01", "core_start_f": 0, "core_end_f": 240, "start_f": 0, "end_f": 272,
              "strips": ["s000001", "s000002"], "words": [0, 31],
              "attention": [{"kind": "cut", "start_f": 118, "end_f": 119, "source": "measure.shots", "note": ""}]}]
}
```

Rules:

- **Coverage.** Every frame `0..frames-1` appears in exactly one strip tile, one difference tile and one overview tile. `verify DIR/prepare.json` proves it by counting ranges.
- **Strip layout.** Portrait or square source (`height >= width`): 4 columns by 1 row, default `tile_w` 384. Landscape: 2 by 2, default `tile_w` 768. `tile_h` follows the aspect ratio, rounded to an even number. One downscale from the source with Lanczos, nothing else. JPEG quality 90. A strip's long edge is at most 1568 px; if a requested `frame_w` would exceed that, `prepare` lowers the number of columns. It never drops frames and never upscales: `tile_w` is at most the source width. The last strip pads with black tiles.
- **Frame identity.** Frames are decoded in one pass at constant frame rate `source.fps`, the same numbering `measure` uses; `prepare` fails if its frame count differs from `measure.json`'s `source.frames`.
- **Label.** A band `label_h` px high above each tile, black with white text `f 000123  4.100 s` (frame number zero-padded to six digits, time with three decimals). Padding tiles carry no label.
- **Difference tile** i: absolute luma difference between frame i and frame i-1, multiplied by 4 and clipped, gray on black, same label. Frame 0's tile is black. It guides the eye; it decides nothing.
- **Overview.** Small tiles (portrait 96 px wide, landscape 160), label with the frame number only, as many per sheet as fit in 1568 by 1568, row-major.
- **Chunks.** Target length `chunk_s` seconds. A boundary moves to the nearest cut from `measure.shots` within 1.5 s, then snaps down to a strip boundary. `core_*` ranges tile the video without gaps. `start_f`/`end_f` extend the core by one second on both sides (rounded outwards to strips, clipped to the video). Ids `c01`, `c02`, ...
- **attention[]** is copied from `measure.json`: `cut` (`measure.shots`), `motion` (`measure.motion`), `text` (`measure.text`), `sfx` (`measure.audio`). Hints only.
- **words** is `[first_i, last_i]` of `words.json` entries overlapping the chunk, or `null`.
- Paths inside `prepare.json` are relative to DIR with forward slashes, except `source.path`.

`frames(work_dir: Path, start_f: int, end_f: int, roi: tuple[float, float, float, float] | None = None, width: int | None = None) -> list[Path]` writes the frames `start_f..end_f-1` at full source resolution (or cropped to the normalized `roi`), labelled as above. Tiles are never downscaled unless `width` asks for it. Images are tiled to stay within 1568 px on the long edge; when a single tile is already larger than that (a whole 1080x1920 frame), the image holds exactly one tile at native size, and the caller should pass `roi` to see native pixels. Several images when one is not enough (`DIR/zoom/f000120-000135-<key>_1.jpg`, `_2`, ...). Every frame of the range is present. The command prints the paths, one per line.

### Survey and detail passes

`prepare --watch-mode survey` defaults to 192 px wide tiles and accepts an explicit `--frame-width`. Every normalized frame and difference retains its tile and label. The SHA-256 of `watch-coverage.json` identifies the survey. This manifest binds the source, complete prepare document, actual decoded ranges and JPEG bytes. Source, range, ROI and requested width identify each close-up sheet. Full-resolution detail sheets are streamed from the same normalized sequence.

A survey observation includes `coverage_sha256` and optional `closeups` with `{start_f,end_f,roi,reason}`. `collate WORK` creates `learned-timeline.provisional.json` and `detail-requests.json`. Each request includes the neighbouring frames when available. Requests cover explicit close-ups, unsure events, one-frame events, each crosscheck disagreement and one source-seeded spot check per core. Write `reviews/<id>.json` with `{request,status,finding}`. Use `resolved`, `uncertain` or `rejected`. A resolved review may supply an `event` in the observations event format to add or correct a finding. Request IDs bind both passes to this revision. Final event IDs are assigned after reconciliation. Decision event IDs refer to the provisional timeline.

For independent presentation evidence the host supplies a **trusted read-only transcript directory** via `EDITCLONE_WATCH_AUDIT`. The watcher must have no write access to it. Under `<manifest-file-sha256>/<chunk>/`, `survey.jsonl` and `detail.jsonl` contain the corresponding agent's tool messages, one JSON record per line (message object directly or under `message`). The verifier pairs assistant `Read` calls with absolute `input.file_path` to successful user-role `tool_result` responses with matching `tool_use_id` and base64 image blocks. It compares the returned image bytes with the actual JPEG SHA-256. The host can link these names to its original transcripts. No transcript is copied into a library. Missing, text-only or re-encoded responses leave presentation unverified.

After all survey observations exist, `verify WORK/observations/cNN.json --require-coverage` verifies that chunk's survey and detail responses. `collate WORK --require-coverage` writes the final timeline only after all checks succeed. `verify WORK/learned-timeline.json --require-coverage` reconstructs it independently from the current inputs. Every picture and difference strip in every assigned chunk must have an image response. Overlapping margins count once in the final `survey_review.presented_frames`. Resolved, uncertain and rejected decisions remain in the report. Uncertain and rejected linked events are withheld from the final events. These counts measure presentation. Event detection and model costs require a separate scored probe and model usage records.

## 18. Observations (`editmetry.observations/v1`)

What one watcher writes for one chunk: `DIR/observations/c03.json`.

```json
{
  "schema": "editmetry.observations/v1",
  "source_sha256": "...",
  "chunk": "c03",
  "start_f": 464, "end_f": 752,
  "observer": {"model": "claude-sonnet-5-5", "pass": 1},
  "events": [
    {"id": "c03-e01", "kind": "zoom", "start_f": 512, "end_f": 520,
     "what": "Quick push in on the speaker's face when he says the number.",
     "from": {"scale": 1.0}, "to": {"scale": 1.12},
     "motion": "ease_out",
     "box_norm": null,
     "tied_to": {"type": "word", "w": 41},
     "evidence_f": [511, 516, 520],
     "confidence": 0.8,
     "unsure": ""}
  ],
  "notes": ""
}
```

- `kind`: `cut`, `zoom`, `pan`, `shake`, `speed`, `text_in`, `text_out`, `caption_style`, `transition`, `layer` (picture in picture, frame, split), `graphic` (shape, arrow, emoji, progress bar), `color` (grade, flash, vignette), `effect` (anything composite the watcher cannot reduce to the others), `other`.
- `what` is one or two plain sentences. `from` and `to` are free objects describing the state before and after (scale, position, opacity, text, color, font weight ...); for `cut` both may be `{}`.
- `motion`: `instant`, `linear`, `ease_in`, `ease_out`, `ease_in_out`, `spring`, `overshoot`, `unknown`.
- `tied_to`: `{"type": "word", "w": i}` (index in `words.json`), `{"type": "sfx", "t_s": 4.6}`, `{"type": "cut", "f": 118}`, `{"type": "beat", "t_s": 4.6}` or `{"type": "none"}`.
- `evidence_f`: at least two different frame numbers the watcher actually looked at, each inside the chunk's `start_f..end_f`, and at least one inside `start_f-2..end_f+2` of the event. For a `cut` at frame N: the frames N-1 and N.
- `confidence` 0..1. `unsure` says in words what could not be decided ("" when nothing).
- Events lie inside the chunk range. A watcher reports events of its whole range, including the one-second margins; `collate` removes the doubles.
- `verify` (with `--prepare DIR` or by finding `prepare.json` two folders up) checks the schema, the chunk id and range against `prepare.json`, the event ranges, the evidence rule, unique ids and that `tied_to.w` exists in `words.json`.

## 19. Learned timeline (`editmetry.learned-timeline/v1`)

`collate(work_dir: Path, out: Path | None = None) -> Path` reads every `observations/c*.json`. A chunk without a valid observations file is an error (exit 1, the missing chunk ids on stderr).

```json
{
  "schema": "editmetry.learned-timeline/v1",
  "source": {"sha256": "...", "fps": 30.0, "width": 1080, "height": 1920, "frames": 1800, "duration_s": 60.0},
  "events": [{"id": "e0001", "chunks": ["c03"], "kind": "zoom", "start_f": 512, "end_f": 520, "...": "all fields of the observation event"}],
  "crosscheck": {
    "cut":    {"engine": 7, "watchers": 7, "matched": 7, "engine_only": [], "watchers_only": []},
    "motion": {"engine": 2, "watchers": 3, "matched": 2, "engine_only": [], "watchers_only": [[512, 520]]},
    "text":   {"engine": 25, "watchers": 24, "matched": 24, "engine_only": [[900, 931]], "watchers_only": []}
  }
}
```

- **Doubles.** Two events from different chunks with the same `kind` are one event when their frame ranges overlap with intersection over union at least 0.5 (for `cut`: start frames at most 1 apart). The copy from the chunk whose core contains the event's start is kept; `evidence_f` are merged; `chunks` lists both.
- Events are sorted by `start_f`, then `kind`; ids are renumbered `e0001`...
- **Cross-check** compares watcher events with `measure.json`: `cut` against `shots` boundaries (match within 2 frames), `motion` against `motion[]` and `text` against `text[]` (watcher kinds `zoom`, `pan`, `shake` count as motion; `text_in` paired with the following `text_out` of the same box counts as a text run; match when ranges overlap by at least half of the shorter one). `engine_only` and `watchers_only` list what was not matched. These are the places the interpreter looks at again; neither side is assumed right.
- Deterministic: the same observation files give a byte-identical timeline.

## 20. Library

Location: `--library PATH`, else the environment variable `EDITCLONE_LIBRARY`, else `~/editclone-library`. Record names are ids (section 2) with `-` allowed.

```
library/
  editors/<name>/
    editor.json            editmetry.editor/v1
    style.md               written by the interpreter, final wording by the session's main model
    rules.json             editmetry.rules/v1
    timeline/<sha256 first 12>.json    learned timeline of each reference
    effects.json           {"schema": "editmetry.editor-effects/v1", "seen": [{"title", "source", "start_f", "end_f", "effect": "<name>" | null}]}  (optional)
    overrides.json         editmetry.overrides/v1: the owner's preferences over learned effects (optional, section 23)
    design.json            editmetry.design-language/vN: the editor's design language, with the `planner` block (optional, section 24)
    used-objects.json      editmetry.used-objects/v1: scene objects of our finished and rejected edits in this style (optional, section 24;
                           the older name kullanilan-nesneler.json is read too)
    *.md                   optional prose notes (why the editor draws what, design language); design.json planner.read_first orders them
    evidence/              images, local only
  effects/<name>/
    effect.json            editmetry.effect/v1
    recipe/                our own re-drawing (section 21)
    preview.mp4            rendered from the recipe, never the reference's picture
    match.json             comparison rounds and what still differs
    notes.md               must have a "## Where the editor uses it" section (every instance, the trigger, where it held but was not used)
    compare/               side-by-side sheets and video reference | ours, local only
    evidence/              images, local only
```

`library.store`: `root(path: str | None = None) -> Path`, `editors(root: Path) -> list[dict]`, `effects(root: Path) -> list[dict]` (each dict: `name`, `dir`, plus the record's json), `check_record(record_dir: Path) -> list[str]` (empty list = valid).

**editor.json**

```json
{
  "schema": "editmetry.editor/v1",
  "name": "our-reels-editor",
  "title": "Our reels editor",
  "created": "2026-12-04",
  "sources": [{"sha256": "...", "label": "reel 1", "duration_s": 58.4, "fps": 30.0, "width": 1080, "height": 1920, "frames": 1752, "frames_seen": 1752, "learned": "2026-12-04"}],
  "models": {"watch": "claude-sonnet-5-5", "interpret": "claude-opus-5-5", "final": "claude-fable-5-2"},
  "counts": {"observation": 12, "candidate": 9, "rule": 0}
}
```

`frames_seen` must equal `frames` for a source to count as learned. `counts` must equal the number of entries of each status in `rules.json`. No path to a reference file appears in a record.

**rules.json**

```json
{
  "schema": "editmetry.rules/v1",
  "editor": "our-reels-editor",
  "rules": [
    {"id": "r01", "status": "candidate",
     "title": "Punch in when a number is spoken",
     "does": {"element": "punch_in", "params": {"scale": 1.12, "ramp_f": 6}},
     "when": [{"signal": "number_spoken"}],
     "not_when": [{"signal": "since_last_same_s", "op": "<", "value": 2.0}],
     "support": {"videos": 1, "times": 9, "opportunities": 14,
                 "counter_examples": [{"source": "<sha256>", "f": 1203, "note": "number spoken during a b-roll shot, no zoom"}]},
     "limits": {"cooldown_f": 45, "max_per_min": 12},
     "otherwise": "nothing",
     "evidence": [{"source": "<sha256>", "start_f": 512, "end_f": 520}],
     "confidence": 0.6,
     "note": ""}
  ]
}
```

- `status`: `observation` (seen once), `candidate` (seen at least twice, in one video), `rule` (seen in at least two different videos). `verify` enforces: `rule` needs `support.videos >= 2`; `candidate` needs `support.times >= 2`; an entry with `support.times == 1` is an `observation`. Repeats inside one video are not independent evidence.
- `does.element` is an element id (section 9), or `effect:<name>` for a learned effect, or `caption` / `cut_rhythm` / `sound` / `structure` for rules that set parameters of the whole edit; `params` holds them.
- `when` and `not_when` are lists of conditions, all of `when` must hold and none of `not_when`. A condition is `{"signal", "op"?, "value"?}`. Machine signals (the engine can compute them on a recording): `number_spoken`, `sentence_start`, `sentence_end`, `question`, `pause_before_s`, `pause_after_s`, `loud_word`, `section_start`, `first_seconds`, `last_seconds`, `since_last_same_s`, `since_last_cut_s`, `shot_length_s`, `word_is` (value: list of words). Judgement signals need a model: `{"signal": "model", "value": "the speaker makes a surprising claim"}`. The rule-based planner applies only rules whose conditions are all machine signals; an agent planner may apply all.
- `otherwise` is always `"nothing"`: where the condition cannot be seen, the rule is not applied. `limits` caps repetition. `support.opportunities` counts how often the condition held, `times` how often the editor then did it.
- `evidence` ranges must lie inside the named source's frame count (checked against `timeline/`).

**What `library check` and `verify <record dir>` enforce** (each failure is one line naming the file):

- Editor: `editor.json`, `rules.json`, `style.md` and `timeline/<sha12>.json` for every source; names agree; `counts` equal the statuses in `rules.json`; evidence ranges fit the source; optional `effects.json` and `overrides.json` match their schemas, name only known sources and effects that exist on the Effects shelf; a rule `effect:<name>` must exist on the Effects shelf.
- Editor, optional files: `design.json` and `used-objects.json` (or `kullanilan-nesneler.json`) match their schemas and name this editor.
- Effect: `effect.json` schema and cross-field rules; `notes.md` with a non-empty `## Where the editor uses it` section; `described` only for `not_reproducible` and the other way round; `general` only with all six tests passed; `accepted` needs `recipe/` with an entry point the composer can run, a non-empty `preview.mp4` and `match.json`; a `not_reproducible` record has no `recipe/`. **Entry point** (one rule, `editclone.apply.recipe.entry_point`, used by both the check and the composer): `recipe/apply.py` defining `make(ctx, placement)`; or `recipe/build.py` only for the effects an engine adapter drives (`card-list-page`, `path-metaphor-page`, `settle-out-entry`, `two-size-captions`, `warm-light-leak`). Any other effect with only `build.py` is refused by both.
- Both: no JSON key `path` whose value names a file, no absolute local path in any JSON string, no picture or sound file in the record's top folder (they belong in `evidence/` or `compare/`; `preview.mp4` of an effect is our own drawing). `evidence/` and `compare/` are not read.
- `library export` copies a valid record without `evidence/`, `compare/` and caches, and warns about every copied text file that still mentions an absolute local path (a recipe's default tool path, for example).

**style.md** has these headings, in this order, each with at least one sentence: `## Summary`, `## Rhythm`, `## Framing and motion`, `## Text and captions`, `## Sound`, `## Structure`, `## Signature moves`, `## Never does`, `## Open questions`. It names no real person or channel. It may be written in any language; the headings stay in English.

## 21. Effects (`editmetry.effect/v1`)

```json
{
  "schema": "editmetry.effect/v1",
  "name": "stacked-word-slam",
  "title": "Stacked word slam",
  "summary": "Three words drop in one after another, each overshoots and settles, the last one turns yellow.",
  "class": "redrawable",
  "kind": "overlay",
  "duration_f": 36,
  "params": {"type": "object", "properties": {"words": {"type": "array"}, "accent": {"type": "string"}}, "required": ["words"]},
  "defaults": {"words": ["ONE", "TWO", "THREE"], "accent": "#FFE14A"},
  "learned_from": {"sha256": "...", "start_f": 120, "end_f": 156},
  "match": {"rounds": 3, "left_over": "shadow is slightly softer than the reference"},
  "generalization": {"tests": [{"name": "other_text", "passed": true}, {"name": "other_duration", "passed": true}, {"name": "other_color", "passed": true},
                               {"name": "other_aspect", "passed": true}, {"name": "other_background", "passed": true}, {"name": "unseen_recording", "passed": true}],
                     "verdict": "general"},
  "status": "accepted"
}
```

- `learned_from` (the reference range the effect was learned from) or, for an effect designed in an editor's look for a new recording and never seen in a reference, `designed_from: {editor, effects?, note}`. Exactly one of the two.
- `class`: `redrawable` (text and caption motion, shapes, shadow, blur, wipes and slides, zoom, shake, speed and color changes, picture in picture, layered 2.5D depth), `partial` (simple 3D with ready-made models, text loosely following an object, or the supported single-speaker portrait matte of section 27), `not_reproducible` (general face/body tracking, custom 3D models, smoke and fluids, relighting, generative additions). A `not_reproducible` record has a description and notes, no recipe, and `status` `described`.
- `kind`: `overlay` (a transparent layer drawn above the picture), `transform` (keyframed change of the picture itself: scale, position, rotation, blur, brightness, saturation, speed), `composite` (both).
- `status`: `draft`, `accepted` (a person looked at reference and re-drawing side by side and accepted), `described`. `verdict`: `general` only when all six generalization tests passed; otherwise `this_clip_only`, and such an effect is not offered for other recordings.
- **Recipe, overlay part**: a HyperFrames project in `recipe/` following section 13 (no animation library, pure function of time, `hf-seek`, `data-duration`, `data-no-timeline`); parameters arrive as `window.EDITCLONE_PARAMS`, written by the runner into `recipe/params.js` before rendering; the page must render at any output size given in `params.size`. **Transform part**: `recipe/transform.json`, keyframes over the effect's own duration (0..1) for the properties named above, each with an easing name from section 18's `motion` list. The runner, the comparison images (reference, re-drawing and difference side by side, aligned in time) and the numeric match are specified in a later revision of this section, before the effect lane starts.

## 22. Models (for the skill; the engine does not care)

- **Watching** a chunk (seeing and recording): Sonnet, if it catches as much as Opus on the probe video (a synthetic video with known 1, 2, 4 and 8 pixel moves, soft shadows and small text changes); otherwise Opus.
- **Interpreting** (whole-video structure, collated timeline to rules, effect analysis, writing and comparing recipes, planning an edit, reviewing the output): Opus.
- Optional `survey` and `detail` model settings inherit `watch` and `interpret` respectively when absent.
- **Final wording** of `style.md`, `rules.json` and an effect's description: the session's main model (the strongest one the user has).

The skill reads the model of each role from `skill/models.json` (`{"watch", "interpret", "final"}`; `"session"` = the main conversation does it itself). No model name is written in engine code.

## 23. Apply (`editmetry.apply-plan/v1`)

`apply` renders the user's recording with learned effects placed on it. The plan is written by the planner agent (`skill/references/apply-planner.md`) from the editor's rules and the effects' "Where" sections; the engine resolves, checks and renders it. Where no rule's condition is seen, nothing is placed.

```json
{
  "schema": "editmetry.apply-plan/v1",
  "recording": {"path": "/abs/or/relative/recording.mov", "words": "rec/words.json"},
  "output": {"width": 1080, "height": 1920, "fps": 30, "loudness_lufs": -14.0},
  "keep": [{"raw_start_s": 0.0, "raw_end_s": 17.066667}, {"raw_start_s": 17.166667, "raw_end_s": 29.233333, "note": "0.1 s removed"}],
  "library": null, "editor": "our-reels-editor", "overrides": null,
  "allow": {"draft": false, "this_clip_only": false},
  "placements": [
    {"id": "leak-51", "effect": "warm-light-leak", "at_f": 51, "params": {}, "options": {"flat_after_scale": true}, "rule": "r01"},
    {"id": "push-1", "effect": "settle-out-entry", "at_word": {"w": 26, "text": "zorunda"}, "until_f": 437, "params": {"direction": "in"}, "rule": "r03"},
    {"id": "page-b", "effect": "path-metaphor-page", "at_f": 512, "until_f": 649, "params": {},
     "set": {"phrases.0.at_s": {"$word": 42}, "camera.punch.at_s": {"$word": 46}}, "rule": "r07"}
  ]
}
```

- Paths in a plan are absolute or relative to the plan file. A plan is a local file; it is never shared.
- **Time map.** `keep` lists the kept ranges of the recording in recording order (no overlap, no reordering in v1). Range k contributes `round((raw_end_s - raw_start_s) * fps)` output frames; the ranges tile the output from frame 0. Output frame f of range k shows recording time `raw_start_s + (f - out_start_f) / fps`, taken by **sample and hold**: the recording frame on screen at that instant (`floor(t * recording_fps + 1e-6)`), never a blend. `output.frames` (optional) trims the end. The picture is scaled to cover the output size and centre-cropped. Sound is the same ranges joined with hard splices; `loudness_lufs` (default −14) normalizes it in two passes, `null` keeps the recording's level.
- **Words** are the recording's `words.json` moved onto the output timeline (cut words dropped, a word cut in half keeps its kept part, `i` stays the recording index). They are handed to recipes as `ctx.words` and written to `apply-log.json`.
- **Placements.** `at_f` (output frame) or `at_word` (`{w, edge, text?, offset_f?}`: the word's start or end on the output timeline, `round(t * fps) + offset_f`; `text` is checked like an anchor; a word in removed material is an error). `until_f` / `until_word` optional: for a transform it holds the end state until then and never runs past it; for an overlay or a page it is the end of the effect. `params` are the recipe's parameters (merged over the recipe's defaults by the recipe itself); `set` assigns dotted paths (`"phrases.0.at_s"`) in the merged parameters before timing is resolved; any `{"$word": i, "edge"?}` inside `params` or `set` becomes that word's output time in seconds. `options` are adapter options. `rule` names the rule in `rules.json` the placement follows.
- **Person matte.** A placement may carry `matte: {backend: auto|modnet|mediapipe, device?: auto|cpu|cuda, fallback: plain_card|error}`. All matte placements in one run use the same settings. `auto` tries MODNet, then MediaPipe, then the one scene-level fallback. A failure never switches masks halfway through a scene.
- **Words cut in half.** A word whose start (end) lies in removed material but whose middle was kept anchors on its first (last) kept instant, exactly where the caption shows it; only a word with nothing kept is an error ("lies in material that was cut away").
- **Editor.** `editor` names the editor this edit is in the style of; `apply --editor ID` must agree with it. Its `overrides.json` applies.
- **Decorative text.** A placement with `"decorative": true` draws text that is not meant to be read; `apply-log.json` carries the flag and the text gate exempts that span from the size rule (section 26).
- **Effects** are looked up in `library/effects/<name>/`. `described` and `not_reproducible` effects cannot be applied; a `draft` or a `this_clip_only` effect only when `allow` says so.
- **Owner overrides** (`editmetry.overrides/v1`): the plan's `overrides` file, else `library/editors/<editor>/overrides.json` when it exists. Each entry `{effect, params, set?, applies_to?, reason?, ...}` applies to placements of that effect (`applies_to`, when given, lists placement ids or `params.direction` values) and is deep-merged **on top of** the placement's `params` (`set` entries too). The learned effect record is never edited for taste.
- **Sound effects (`sfx`).** Optional top-level list `{path, at_f | {"$word": i, "edge"?, "offset_f"?}, gain_db (default -6), id?}`; `path` is absolute or relative to the plan and must exist, `at_f` must lie inside the output. An effect record may carry `sound: [{file, at_rel_f, gain_db?}]` (`file` relative to the effect folder, `schemas/effect.schema.json`); each event is added at the effect's start frame + `at_rel_f` unless the placement says `"sound": false`. Mix: the voice is normalized as before (`loudness_lufs`), each sfx is delayed to its frame (`adelay`, sample exact), all are mixed with `amix` (`normalize=0`) and a limiter holds the peak at -1 dBTP. A recording without sound plus sfx gets a silent bed. `apply-log.json` carries `sfx` (`id`, `path`, `at_f`, `gain_db`, `source`).
- **Grade (`grade`).** Optional list `{from_f?, to_f?, exposure (stops), contrast, saturation (factors, 1 = unchanged), temperature (-1..1 warm +; larger values are kelvin-ish, 1000 = 1.0), highlights (-1..1)}` over output frames `[from_f, to_f)` (default: all). It is applied to the recording frame before every stage, so overlays, cards and transitions are never graded. Entries apply in list order; no `grade` renders exactly as before. Logged as `grade` in `apply-log.json`.
- **Layer order.** Each output frame starts as the recording frame and passes the active renderers stage by stage: `source` (replaces the picture; may use it, e.g. inside a card), `overlay` (captions, graphics), `transform` (scale, move, blur of the whole picture), `transition` (sees the finished picture). Plan order decides inside a stage. Hence **captions are burnt in before transforms** and move with the picture. Two `source` or two `transform` placements may not overlap.

**Recipe interface.** One factory per effect: `make(ctx, placement) -> renderer`, from `recipe/apply.py` in the record when present, else from an engine adapter (`editclone.apply.adapters`, for records written before this interface: they call the record's `recipe/build.py` functions unchanged).

```python
ctx: ApplyContext        # width, height, fps, frames, work_dir, words (output timeline), size "WxH",
                         # hyperframes() -> CLI path, matte_at(f) -> HxW float alpha or None for plain card,
                         # layer_dir(effect, *key) -> (folder, done), layer_done(folder), fresh(folder)
placement: dict          # id, effect, at_f, until_f | None, params, set, options, record_dir, rule, overrides
renderer.stage: str      # "source" | "overlay" | "transform" | "transition"
renderer.start_f, renderer.end_f   # output frames it touches, end exclusive, inside the output
renderer.prepare() -> None         # render once (HyperFrames layers ...), cached in ctx.layer_dir() by content
renderer.frame(f, picture) -> picture   # H x W x 3 uint8 RGB in, same out
```

Adapter options: `warm-light-leak` `flat_after_scale` (the incoming shot keeps scale 1.0; use it when a transform drives the zoom or the incoming picture is a page). A changed recipe that no longer offers the functions an adapter calls is an error naming them.

**apply-log.json** (`editmetry.apply-log/v1`): `plan_sha256`, `recording` (fps, size, audio), `output`, `time_map` (`raw_start_s`, `raw_end_s`, `out_start_f`, `out_end_f`), optional `matte` (requested/used/provider/reason/cache key/mask count/bytes), `placements` (`id`, `effect`, `stage`, `start_f`, `end_f`, `entry`, `rule`, `overrides`, `decorative`, optional `matte`), `words`, `frames` (`f`, `raw_f`, `layers` in drawing order), `wall_s`.

**Recipes and the checkout.** Before a recipe file is imported the engine sets `EDITCLONE_REPO` to this checkout (unless the user set it), so a recipe that carries another computer's path as a default never uses it. `library export` and `doctor` warn about such defaults.

**sbs** puts A and B side by side at B's height and frame rate (A scaled with Lanczos, aspect kept), each with a label row: its name and the frame number. `--diff` adds a third panel, the absolute difference ×4. `--range A-B` keeps frames A..B-1 (numbers stay absolute). Sound is B's. It is the tool an owner judges a re-drawing or an applied edit with. The filter graph is passed inline (`-filter_complex`); when the FFmpeg build has no `drawtext` (no libfreetype), the labels are drawn with Pillow on the decoded frames (same layout).

## 24. Editor profiles and planner inputs (`editmetry.planner-inputs/v1`)

The apply planner brief (`skill/references/apply-planner.md`) holds only questions and the order of work. **Every taste choice is read from the chosen editor's record**, mostly from the `planner` block of its optional `design.json` (`schemas/design.schema.json`; other keys of `design.json` are free-form). Ten editors give ten different edits of one recording; nothing of one editor leaks into another's plan (`tests/library_profile`).

| `planner` key | What the planner reads there | Legacy fallback (records written before this section) |
|---|---|---|
| `read_first` | record prose files, in reading order | every `.md` of the record, `style.md` first |
| `thinking_order` | the editor's order of decisions for a new script | `design.json` `recipe_new_scene` |
| `sentence_jobs` | the jobs a sentence can have | `word_to_move[].word_type` |
| `surfaces` | `[{id, use_for: [jobs], note?}]`: where each job lands | none |
| `structure` | whole-video structure (opening, ending, how many blocks) | `rhythm.rules` |
| `budget` | limits per block and per video | `simplicity` |
| `alphabet` | effects and moves reused on every video | `use_now_package` |
| `reference_content` | what the reference videos showed (never reused) | none |
| `assets` | `{kinds, look, drawn_only}`: what goes on screen, the look of any image prompt, what may be drawn in code | none |
| `checks` | the editor's own frame checks | none |
| `never` | what the editor never does | `never` |

**Sound, look and footage (optional `planner` keys).** `sound` `{sfx_per_10s, sfx_on_join_share 0..1, music_bed {present, lufs_below_voice?}, events [{on, sfx}]}` is the editor's measured sound; `look` `{luma_mean 0..255, saturation_mean, white_point?, notes?}` its measured look; `footage_requirements` `{framing?, headroom_min_h?, camera_motion?, light?}` what it needs from a raw recording; `budget` may also hold `events_per_s {hook: [min,max], body: [min,max]}` and `hook_events_first_3s`. They are passed through into `profile` when present and are never listed as `missing`. The planner places `sfx` and a `grade` (section 23) to match them. `brief --recording FILE` measures the raw recording (first 30 s: mean luma, and whether the background border moves = camera motion; no model) and lists plain sentences in `footage_warnings` (`footage_measured` holds the numbers). Headroom needs a face box and is not measured: a `headroom_min_h` requirement is reported as "look at the first frame".

`editclone brief --editor ID [--out FILE]` writes `editmetry.planner-inputs/v1`: `editor`, `title`, `record` (`editors/<id>`, library-relative), `counts`, `sources` (label, length, size), `profile` (all eleven keys; a missing list is `[]`, a missing object `{}`), `field_origin` (where each key came from), `missing` and `legacy` (key lists), `rules` (id, status, title, does, when, not_when, limits, note, support counts), `effects` (every effect a rule or the alphabet names: `in_library`, `status`, `verdict`, `usable`, `why_not`), `overrides` and `design` (file names or null), `used_objects` (`file`, `objects`, `rejected`). It holds no absolute path and is deterministic. A planner answers a question whose key is `missing` from the prose files or not at all, and tells the owner.

**used-objects.json** (`editmetry.used-objects/v1`): `{schema, editor, note?, edits: [{video, date, object, scenes}], rejected?: [{..., why_rejected}]}`. Step 3 of apply reads it (an object used before is not picked again unless the script's idea is literally the same); step 5 appends one entry per finished edit.

## 25. Voice chain (`editclone voice`)

One Whisper pass over a whole recording merges retakes into one long word, so the transcript and the speech cut of a recording come from the voice chain. All local (faster-whisper from disk, DeepFilterNet when installed); nothing is downloaded.

- `voice prepare` -> `DIR/clean.wav`, `words.json` (`editmetry.words/v1`, every take, chunk by chunk, recording time), `words_chunked.json`, `islands.json`, `suspects.json`, `map.md` (islands, SUSPICIOUS spots from scans A/B/C, automatic proposals), `manual-draft.json`, `prepare.json`, `inputs.json`.
- `voice manual` reads the reviewed `manual.json` (`cuts` by island or time, `deliberate` repeats, `keep_pauses`) -> `preview.wav`, `plan.json`, the **repeat gate** (the preview is transcribed again; a leftover repeat fails and is listed in `leftover-suspects.txt`), and `check.html` only when it passed.
- `voice apply` takes the owner's choices (`--sentence "Voice check: 3, 19 wrong; 86 cut too."` or `choices.json`) -> `final.wav`, `final-words.json`, `keep.json`, `apply-report.json`. The join gate refuses a join that is loud at its edge.
- **keep.json** (`editmetry.voice-keep/v1`): `{schema, inputs: [file names as given], keep: [{input, raw_start_s, raw_end_s}]}`, kept ranges of the original recording(s) in order, no sub-frame slivers. The apply plan's `keep` copies `raw_start_s`/`raw_end_s`; a planner may drop more, never re-add a cut take.
- A `SKIPPED:` line (no speech model, `--fast`) makes the result `PARTIAL`, which is never a pass.

## 26. Gates (`editmetry.gates-report/v1`)

`editclone gates <video>` runs four gates and writes `<video>.gates.json` (or `--report`): `{schema, video, lufs_target, tolerance, result: PASSED|FAILED|INCOMPLETE, failed: [names], skipped: [names], gates: [{name, status: passed|failed|skipped, summary, numbers, reasons, seconds, ...}]}`. A failing gate exits 1. A gate that could not measure is `skipped` and the run `INCOMPLETE` (exit 1; `--allow-skipped` makes it 0 when nothing failed): **not measured is never a pass.** A gate that crashes counts as failed.

- `black_frozen`: black, empty and frozen stretches (a held card is allowed).
- `loudness`: integrated loudness within `--lufs` +- `--tolerance`, true peak <= -1 dBTP.
- `sync`: audio and video stream lengths and starts, frame count, optional `--expected-seconds`.
- `text` (EasyOCR, optional extra `ocr`; models never downloaded): at least `--ocr-frames` samples and **at least one per second**. Sizes scale by the frame's **shorter side** (1080 for a vertical reel). (1) **Size**: the ink height of a text line (measured from the pixels inside the OCR box, not the padded box) below `--min-text-px` (default 30 px at 1080, about 10 px on a 360 px phone) fails, unless the frame lies in a placement marked `"decorative": true` in `apply-log.json` (next to the video, or `--apply-log`). (2) **Phone pass**: the frame shrunk to 360 px wide is read again; a text at least `--min-height` (48 px at 1080) high that is not found again fails; a smaller one is listed as information.

### Object checks on the encoded output

An apply plan may include `visual_checks`. Each entry names the placement, object, normalized output ROI and half-open output-frame window. For `pop_in`, `entry` is `slide`, `fade`, `hard` or `flash`. A slide also specifies `direction` of travel and `travel` as a fraction of the canvas width or height. For `z_order` the named object is in front of `behind` in the same placement, or in `behind_placement`. Optional `allow_overlap` ranges exempt intentionally reversed frames. A one-frame check requests single-frame priority.

In a check window a recipe can return a straight uint8 RGBA canvas via `object_layer(f, name)`. A transparent image represents a known empty mask. `None` represents unavailable evidence. Subsequent source/transform/transition stages can transport earlier samples via `transform_layer(f, rgba)`. If this is unavailable, the sample is omitted. The composer crops samples after those stages. The apply log binds the plan, final MP4 and object-trace manifest by SHA-256. The manifest binds every isolated PNG.

`gates VIDEO --apply-log LOG` runs the declared object gates in addition to the four standard gates. `--require-visual-checks` also accepts a sibling apply log and makes missing visual checks or evidence incomplete (exit 1 even with `--allow-skipped`). Each failure reports the object, placement, ROI, observed value, first failing frame and a crop from the decoded final.

- `pop_in` compares a three-frame baseline and three settled frames around the entry. It estimates visible area, opacity and centroid from the isolated settled color against the local background. For a slide, first-visible area at least 90% of settled area and less than 70% of planned signed travel fails. A fade at settled opacity on its first visible frame and an isolated one-frame appearance also fail. Hard entries and planned flashes are permitted. Strong background changes, inadequate contrast and objects without a distinguishable dominant color give insufficient evidence.
- `z_order` compares final RGB to both isolated colors where the two alpha masks are opaque. More than 10% clearly reversed for three successive frames fails. A one-frame priority check fails on that frame alone. Ambiguous colors or a missing required layer give insufficient evidence. These are initial thresholds calibrated on the synthetic sibling videos.

## 27. Person matte (`editmetry.matte/v1`)

Matting is a separate local engine step. It reads exactly the scaled and centre-cropped RGB frame that `apply` uses, then writes one-channel 8-bit grayscale PNG masks: black background, white person, soft values at the edge. Output-to-recording mapping uses section 23's sample-and-hold `TimeMap`; repeated recording frames with identical geometry share one PNG. The recording is never modified.

`matte.json` contains `source_sha256`, output size/fps/frame count, requested and used backend, actual provider, model digest, processor version, cache key, unique mask count, compressed bytes and one `{out_f, raw_f, file}` row per output frame. The cache key covers source, weight, preprocessing version, provider, time map, crop and output size. Producers render into private temporary folders and publish only after every expected PNG and dimension validates; an incomplete public entry is rebuilt.

`auto` is MODNet photographic ONNX through ONNX Runtime, then MediaPipe Selfie Segmenter in VIDEO mode, then `plain_card`. Setup is the only downloader: exact byte length and SHA-256 are pinned in `models/matte-manifest.json`, and `MATTE_NOTICE.txt` is copied beside the weights. Engine commands never fetch a model. Matting is optional: `doctor` reports missing ONNX Runtime, MediaPipe or weights as WARN, and a failed or skipped matte download never stops setup. If both model paths fail, a placement with `fallback: plain_card` keeps the whole scene as a normal card; masks never turn on or off mid-scene. `fallback: error` stops apply.

Only the single-speaker portrait-card composite is supported: the room is clipped inside the rounded card, while the person alpha is drawn a second time only in the allowed region outside the card's upper edge. The same RGB transform is used for room and matte, so the subject cannot drift one frame from the card. General tracking and multi-person selection remain `not_reproducible`.

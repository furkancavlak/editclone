# Contracts

Binding for every module. The JSON Schemas in `schemas/` are the machine-checked part; this file explains meaning and rules the schemas cannot express. Only the maintainer edits this file and `schemas/`.

## 1. Pipeline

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

## 3. Commands

`python -m editmetry <command>`; the argument surface is fixed in `src/editmetry/cli.py`. Each command is `main(args: argparse.Namespace) -> int` in the module listed there.

| Command | Module | Reads | Writes |
|---|---|---|---|
| `doctor [--json]` | `editmetry.doctor` | system | report on stdout; exit 0 all good, 1 something missing |
| `measure <video> --out DIR [--lang] [--no-speech]` | `editmetry.measure.bundle` | video | `DIR/measure.json`, `DIR/words.json` |
| `card <measure.json> --out FILE [--name]` | `editmetry.card.build` | measure | style card |
| `plan <raw measure.json> <style-card.json> --out FILE --auto [--target-seconds]` | `editmetry.plan.auto` | measure, words, card | edit plan |
| `validate <edit-plan.json>` | `editmetry.plan.validate` | plan (+ the words file it names) | error list on stdout; exit 0 valid, 1 invalid |
| `render <edit-plan.json> --out DIR [--no-overlay] [--draft]` | `editmetry.render.compose` | plan, raw video | `DIR/final.mp4`, `DIR/captions.srt`, `DIR/render-log.json` |
| `check <DIR> --ref <measure.json>` | `editmetry.check.report` | `DIR/final.mp4`, reference measure | `DIR/out-measure/measure.json`, `DIR/quality-report.json` |
| `view <DIR> [--open]` | `editmetry.view.build` | everything in DIR | `DIR/report.html` |
| `run <reference> <raw> --out DIR` | `editmetry.pipeline` | two videos | all of the above under DIR |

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

`info` is `source{}` from section 4. All functions raise `editmetry.proc.ProcError` or `editmetry.proc.ToolMissing` for external failures and `ValueError` with a clear message for bad input; they do not print.

## 11. Local servers

Any local HTTP server that feeds frames or assets to a renderer page listens with a queue of at least 128 and retries on the page side wait before retrying. (A default queue of 5 overflows when several renderer pages load at once.)

## 12. Clarifications

- `events[].action` is `{type, ...parameters}`: the schema leaves the object open; `validate` checks the parameters against `elements/<type>.json` `params`.
- Element `track` is one of the six event tracks or `spine` (for `hard_cut` and `jump_cut`).
- `style-card.structure.sections[]` items are free-form objects in v1 (`{label, start_s, end_s, note}` recommended). `hook_window_s` uses the measured-value form.
- `audio.lufs_i`, `true_peak_db` and `music_ratio` are plain numbers.
- Schemas are checked through `editmetry.schema.errors(obj, name)`; every writer validates its own output before saving and every reader validates what it loads.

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

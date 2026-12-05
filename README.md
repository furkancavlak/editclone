# editmetry

Show Claude a finished video. It watches every frame, works out how the editor edits, re-draws the editor's effects in its own code, and applies them to your own recording.

editmetry is a Claude Code skill plus a small engine. The intelligence is in the models you run inside Claude Code; the engine prepares what they look at, checks what they write and renders the result. The engine never calls a model.

## Status (December 2026)

Early, but the whole loop has run once on real footage:

- A 29-second vertical reel (874 frames) by one editor was watched frame by frame by four watcher agents (85 events written down, every one with the frames that prove it).
- Five effects were taken apart and re-drawn in our own code (a warm light leak at every block change, a settle-out zoom on every talking-head entry and its mirror push-in, two-size captions, a list page with the speaker in a card, a path-metaphor page). The owner compared each one side by side with the original and accepted it.
- `editmetry apply` then rebuilt the reel from the owner's raw recording with only those five effects. The result is frame-identical to the hand-built composition it replaced.

That is one editor and one video. Every rule learned so far is a `candidate` or an `observation`, not a confirmed habit.

## What works today

| Step | Command | What it does |
|---|---|---|
| Prepare | `editmetry prepare <video> --out WORK` | every frame as labelled strips, difference strips, an overview, chunks for watchers; words with times |
| Look closer | `editmetry frames WORK --range A-B [--roi]` | full-size frames of a range |
| Collate | `editmetry collate WORK` | merges the watchers' notes into one timeline and cross-checks it against measured cuts, motion and text |
| Verify | `editmetry verify <file or record>` | checks anything an agent wrote |
| Library | `editmetry library list / check / export` | the Editors and Effects shelves; `check` with no folder checks the whole library; `export` copies a record without the reference's pixels |
| Apply | `editmetry apply apply-plan.json --out OUT` | cuts the recording by a time map, places learned effects on frames or words, applies the owner's preferences, renders `final.mp4` and a per-frame log |
| Compare | `editmetry sbs A B --out FILE [--diff]` | side by side with labels and frame numbers, optional difference panel |

The skill (`skill/SKILL.md`) drives the agents: watchers (`skill/references/watcher.md`), effect builders (`skill/references/effect-builder.md`) and the apply planner (`skill/references/apply-planner.md`). Which model does what is set in `skill/models.json` (`watch`, `interpret`, `final`), not in code. The rule everything follows: **where the condition is not seen, do nothing.**

The older numeric path (`measure`, `card`, `plan --auto`, `render`, `check`) still works and gives the agents a map and a cross-check.

## What it costs

Measured on the reel above:

- Watching a 29 s reel with Opus watchers: about 1.5 to 2 million tokens.
- Learning one effect (taking it apart, re-drawing, comparison rounds, generalization check): about 200,000 to 500,000 tokens.

You need your own Claude subscription with Claude Code; this is what the agents run on. The code is free and open source; there is no paid tier, key or account of ours. Everything runs on your computer.

## What it cannot do yet

- **Plan a recording the editor has never seen, on its own.** Today the planner agent writes the apply plan from the rules and the engine checks and renders it; turning `rules.json` into a plan for a new recording without that hand-holding is the next step, and it has not been tried beyond the reel.
- **Learn where an editor cuts speech.** That needs the uncut raw recording and the editor's final of the same recording. The reel we learned from had been cut before it reached the editor, so no cut rule exists yet.
- **Use the editor's fonts.** Re-drawings use open fonts (Inter), so text is close to the original but not the same typeface.
- **Hear.** Watchers read words and sound-hit times; which music or sound effect was used is not learned.
- **Re-draw everything.** Text motion, wipes, zooms, light leaks, pages and layered depth can be re-drawn; cutting a person out of the background, custom 3D models or smoke cannot, and the library says so (`not_reproducible`).
- **Reorder footage in apply.** Kept ranges must follow the recording's order.

## Privacy

Videos you learn from never leave your computer. A library record holds descriptions, rules and our own re-drawn recipes. Frames of the reference live only in a record's `evidence/` and `compare/` folders; every check skips them and `library export` leaves them out.

## Install

Python 3.12 (`pip install -e .[dev]`), Node.js (`npm install`, for HyperFrames), and FFmpeg on PATH. To use it as a Claude Code skill, copy or link `skill/` to `~/.claude/skills/editmetry/` and run the engine from this checkout. Contracts: `docs/contracts.md` and `schemas/`.

## License

MIT. See `LICENSE` and `THIRD_PARTY_NOTICES.md`.

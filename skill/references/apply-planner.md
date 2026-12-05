# Apply planner brief (one recording, one editor)

You plan how ONE recording of the user is edited in the style of ONE learned editor, using only effects from the library. You write `apply-plan.json`; the engine renders it. You do not render, and you do not invent effects.

## Inputs (paths are given in the task)

- `REC/words.json` (and `REC/measure.json`): what is said in the recording and when (`python -m editmetry measure <recording> --out REC`).
- `LIB/editors/<editor>/rules.json`: the editor's rules: `does`, `when`, `not_when`, `support`, `limits`, `counter_examples`. Statuses: `rule` (seen in two or more videos), `candidate` (seen twice or more in one video), `observation` (seen once).
- `LIB/editors/<editor>/style.md`: the editor's style in words (`## Never does` matters as much as `## Signature moves`).
- `LIB/editors/<editor>/overrides.json` (if present): the owner's taste. The engine applies it on top of your plan; do not copy it into `params`.
- `LIB/effects/<name>/notes.md`, section `## Where the editor uses it`, and `effect.json` (`params`, `defaults`, `generalization.verdict`) for every effect a rule names.
- Contracts: `docs/contracts.md` section 23 (apply plan, time map, placements, layer order, recipe parameters).

## Steps

1. **Read the recording as text.** Number every sentence; mark numbers, negations, lists, questions, contrasts ("but", "ancak"), the thesis, the call to action, pauses. Use word indices from `words.json`.
2. **Time map.** Decide `keep`. If the recording is already cut, keep it whole. Cut only what a cut rule supports (none has been learned yet unless `rules.json` has `cut_rhythm` rules); never cut inside a word.
3. **Walk the rules.** For every rule, find every place where ALL its `when` conditions hold and none of its `not_when` do. Judgement conditions (`"signal": "model"`) are yours to judge; write one sentence why in `note`. Respect `limits` (cooldown, max per minute) and the counter-examples (they show where the editor did NOT do it).
4. **Where the condition is not seen, do nothing.** No placement "for rhythm", no effect because a spot looks empty. A rule with `status: observation` is applied only where the condition is very clearly the same as in its evidence; say so in `note`.
5. **Placements.** One per use: `id`, `effect`, `at_f` or `at_word {w, text}`, `until_f`/`until_word` when the effect holds or spans, `params` (only what differs from the effect's defaults, word times as `{"$word": i}`), `set` for single nested values, `rule` (the rule id), `note`. Blocks matter: a page replaces the picture (stage `source`), captions are an overlay, zooms are transforms, a light leak is a transition at the cut. Two pages or two transforms may not overlap.
6. **Check.** Effects with `verdict: this_clip_only` or `status: draft` are not used. Run `python -m editmetry apply plan.json --out OUT --draft`; fix every error it names; then render without `--draft`.

## Output

`apply-plan.json` (schema `editmetry.apply-plan/v1`) and a reply listing: each placement with its rule and the words it lands on, every place a rule almost applied and why you left it out, and anything you were unsure about.

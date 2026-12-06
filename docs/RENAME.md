# Renaming the product

**Done (2026-12-06): the product is EditClone.** Its working name was Editmetry. Nobody had installed it yet, so everything moved to the new name at once, inside and out. This file records what changed, what deliberately kept the first name, and how to rename again.

Find every remaining use of the first name with `git grep -n -i editmetry`. Each hit belongs to one of the groups under "Kept" below.

## Renamed

| Place | Now |
|---|---|
| GitHub repository | `furkancavlak/editclone` (every URL in the repository says so; rename the repository on GitHub to match, old URLs redirect) |
| Plugin and marketplace (`.claude-plugin/`) | `editclone@editclone`; the skill shows as `editclone:editclone` |
| Skill (`skill/SKILL.md`) | `name: editclone`, heading `# EditClone`; trigger phrases unchanged ("editörü öğren", "<isim> ile editle", ...) |
| Command (`bin/`) | `bin/editclone`, `bin/editclone.cmd`; every engine line in `skill/`, the READMEs and `INSTALL.md` |
| Display name (`scripts/product.py` `DISPLAY`) | `EditClone` |
| Python package | `src/editclone/`, `python -m editclone`, pyproject `name = "editclone"`, console script `editclone` |
| Settings | `EDITCLONE_*` (HOME, LIBRARY, CACHE, FFMPEG, FFPROBE, NODE, HYPERFRAMES, REPO, WHISPER_MODEL, WHISPER_DEVICE, CUDA_DLL, DEEPFILTER, EASYOCR_DIR; tests: FIXTURE_TEXTS) |
| Per-user folders | environment `~/.editclone`, library `~/editclone-library`, suggested clone folder `~/editclone`, engine cache `<cache>/editclone/cache` |
| Render internals | `package.json` `editclone-overlay`; `window.EDITCLONE_TIMELINE`, `EditCloneCaptions`, `__editcloneDebugAt`; temp-file prefixes `editclone-*` |

## Kept (on purpose)

| What | Why |
|---|---|
| Schema ids `editmetry.<kind>/v<N>` (and the `$id` `editmetry.design-language`) in `schemas/`, `docs/contracts.md`, the engine, tests and fixtures | Every record already written (the owner's library, plans, voice folders) carries them. `docs/contracts.md` section 2 says so in one line. |
| Read-only fallback to `EDITMETRY_*` settings | `paths.setting()` in the engine and `product.setting()` / `adopt_legacy_settings()` in the setup scripts read `EDITCLONE_<X>`, else `EDITMETRY_<X>`. A `config.json` written under the first name is read the same way (old keys stay). |
| `EDITMETRY_REPO` is still set by the engine and the launcher | Recipes written before the rename read it. |
| `~/.editmetry` and `~/editmetry-library` are used when they exist and the new folder does not | A computer set up under the first name keeps its 2.5 GB environment and its library. Nothing is moved or deleted. The launchers in `bin/` follow the same rule; setup says when it uses the old folder. |
| A plain install under the first name (`~/.claude/skills/editmetry`) | Setup installs `~/.claude/skills/editclone` and prints a NOTE while the old copy is still there (Claude would see two skills). Remove it only with the user's yes. |
| `LICENSE` | Unchanged. |
| This file | History. |

## Renaming again

The places are the "Renamed" table. Two names are derived, not written anywhere else: the installed skill folder is `~/.claude/skills/<name>` where `<name>` is the frontmatter `name` of `skill/SKILL.md`, and the engine command written into an installed copy is the file name in `bin/` (`scripts/bootstrap.py`, `skill_name()` and `launchers()`). Names for display, package, settings and folders live in `scripts/product.py`; the engine's settings prefix lives in `src/editclone/paths.py`. Once people have installed it, keep a read-only fallback for the old settings and folders as above, and keep the schema ids.

# Renaming the product

"Editmetry" is a working name. This file lists every place the name lives, in two layers. Rename layer 1 to change what users see. Layer 2 is internal; it can keep the old name forever (many products keep a code name inside), and changing it has costs listed below.

Find everything at any time with `git grep -n -i editmetry` (about 190 files today, almost all of them layer 2).

## Layer 1: what users see (rename these)

| Place | What to change |
|---|---|
| GitHub repository `furkancavlak/editmetry` | Rename on GitHub (old URLs redirect). The install line `/plugin marketplace add <owner>/<repo>` changes with it. |
| `.claude-plugin/marketplace.json` | `name` (the part after `@` in `/plugin install editmetry@editmetry`), `description`, `plugins[0].name`, `plugins[0].description`. |
| `.claude-plugin/plugin.json` | `name` (skill becomes `/<new>:<skill>`), `description`, `repository`. Must match `plugins[0].name` above. |
| `skill/SKILL.md` | frontmatter `name`, the `# Editmetry` heading, "Setting up Editmetry" in the Setup section, and the command name `editmetry` in every engine line (see "Command name" below). |
| `skill/references/*.md` | the command name `editmetry` in engine lines. |
| `scripts/product.py` | `DISPLAY` (the name in messages). `PACKAGE`, `ENV`, `HOME_DIR`, `LIBRARY_DIR` are layer 2. |
| `README.md`, `README.tr.md` | title, first paragraph, the two install lines, the `editmetry where` / `editmetry setup` mentions. |
| `bin/editmetry`, `bin/editmetry.cmd` | Command name (see below). |

### Command name

The engine command users and agents type is the file name in `bin/` (Claude Code puts `bin/` on the PATH). To rename it: `git mv bin/editmetry bin/<new>` and `git mv bin/editmetry.cmd bin/<new>.cmd`, then replace `editmetry ` at the start of every command in `skill/` and in the READMEs (`editmetry doctor`, `editmetry setup`, `editmetry where`, `editmetry prepare`, ...). The engine's own help text (`src/editmetry/cli.py`, `prog`) and the doctor's hints still say `editmetry`; that is layer 2.

Users who installed under the old name: the plugin id changes, so they run `/plugin uninstall editmetry@editmetry` and install the new one. Their environment (`~/.editmetry`) and library (`~/editmetry-library`) stay where they are as long as `HOME_DIR` and `LIBRARY_DIR` in `scripts/product.py` are unchanged.

## Layer 2: internal (keep, or rename with care)

| Place | Cost of renaming |
|---|---|
| Python package `src/editmetry/` and every `from editmetry ...` / `import editmetry` (src, tests, recipes in users' libraries) | Large mechanical change; learned recipes in users' libraries that import `editmetry` break. Then `PACKAGE` in `scripts/product.py`. |
| `pyproject.toml`: `name`, console script `editmetry = "editmetry.cli:main"`, comments | Follows the package. |
| Setting names `EDITMETRY_*` (HOME, LIBRARY, CACHE, FFMPEG, FFPROBE, NODE, HYPERFRAMES, REPO, WHISPER_MODEL, WHISPER_DEVICE, CUDA_DLL, DEEPFILTER, EASYOCR_DIR, TIMELINE, PARAMS, FIXTURE_TEXTS) | Engine source, tests, `overlay/runtime.js`, `scripts/product.py` (`ENV`), both launchers in `bin/` (`EDITMETRY_HOME`), READMEs, contracts. Users' own settings stop working. |
| Per-user folders `~/.editmetry` and `~/editmetry-library` | `scripts/product.py` (`HOME_DIR`, `LIBRARY_DIR`), `bin/editmetry` and `bin/editmetry.cmd` (the `.editmetry` default), `src/editmetry/library/store.py` (`editmetry-library` default), READMEs, SKILL.md Setup section. Existing users get a fresh setup (2.5 GB of downloads again) unless they move the folder. |
| Engine cache folder `editmetry/cache` | `src/editmetry/paths.py`. Harmless: only a cache. |
| Schema ids `editmetry.<kind>/v1` (in `schemas/`, `docs/contracts.md`, engine, tests; about 130 files) | Every record already written (libraries, plans, voice folders) carries them. Renaming needs a reader for both ids. Recommended: keep. |
| `package.json` `name` (`editmetry-overlay`) and description; `overlay/runtime.js` globals (`EDITMETRY_TIMELINE`, `EditmetryCaptions`, `__editmetryDebugAt`) | Internal to the render; keep. |
| `docs/contracts.md` (67 mentions) | Text; follows whatever layer 2 decides. |
| `CLAUDE.local.md` (not in git), the brain vault's project note | The owner's own notes. |

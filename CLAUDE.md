# HOI4 Mod Manager

A Windows app that keeps Hearts of Iron IV Steam Workshop mods visible in the Paradox launcher (it writes `ugc_<id>.mod` files), shows playsets and lets you switch mods on and off in them. Plans, what's done and what's next live in `docs/IDEAS.md`: read its "Start here" section when coming back to the project.

## Layout

- `hoi4_ugc.py`: the core and the command-line version. All file and database work happens here.
- `hoi4_ugc_app.pyw`: the app window's local server (Edge in app mode). It calls the core; it doesn't duplicate its logic.
- `ui/index.html` plus `ui/css/*.css` and `ui/js/*.js`: the page. `assemble_page` in the app joins them into one page by replacing each `@include` line, because the security policy only allows the one script it hashed. A new css or js file needs its own `@include` line in `index.html` (a test checks this).
- `tests/`: `test_hoi4_ugc.py` (core, ~4 s), `test_app.py` (app server, ~50 s), `launcher_db.py` (a fake launcher database), `test_hooks.py` (the `.claude` safety hook), `ui_e2e.js` (Playwright, optional), smoke tests used by CI.
- `packaging/build_exe.py`: PyInstaller build. `.github/workflows/windows.yml`: tests, build, .exe tests and releases.

## Hard rules

- **Python 3.8 or newer, standard library only.** No third-party packages at run time (PyInstaller is only for building). No `match`, no `list[str]` / `dict[str, int]` / `X | None` in annotations evaluated at run time; use `typing` (`List`, `Dict`, `Optional`). CI tests on 3.8 and 3.12.
- **Keep `hoi4_ugc.py`, `hoi4_ugc_app.pyw` and `ui/` together**; the app imports the core and serves `ui/` from beside itself.
- **Every change the app makes can be undone.** Files that are changed or removed are backed up first and recorded in the run's `changes.json`; created files are moved away on undo, never deleted. Keep that true for any new kind of change.
- **The launcher's database (`launcher-v2.sqlite`) is undocumented.** Reading goes through a copy. Writing follows the rules in the `launcher-db-safety` skill. Never run anything against the real database on a PC; tests use `tests/launcher_db.py`.
- **Checking never changes mods or playsets** (the one exception is the opt-in "keep the launcher set to GOG" setting).
- **Online checks stay off unless the user switches them on**, and send only what the README says they send.
- User's own (non-Workshop) mods are only ever read.

## Running things

```bash
python -m unittest tests.test_hoi4_ugc -q          # quick: core only
python -m unittest discover -s tests -q            # everything (about a minute)
python tests/smoke_app.py python hoi4_ugc_app.pyw  # start the app headless and run a check and fix
node tests/ui_e2e.js                               # optional; needs `npm i playwright`
```

## Automations (`.claude/`, `.mcp.json`)

- A PreToolUse hook (`protect_launcher_db.py`) blocks edits to any `launcher-v2*.sqlite` and shell commands that name a path to the real one; only a database file that is itself inside a `tests` folder is allowed (`tests/test_hooks.py` checks this).
- Editing `hoi4_ugc.py` runs the core tests automatically (~4 s); a failure is reported back to Claude.
- `.mcp.json` adds the Playwright MCP server (Edge) for looking at the UI.
- Skills: `/release` and `launcher-db-safety`. Agents: `code-reviewer`, `ui-reviewer`.

## How changes are made

1. A branch per change. Tidy-ups and refactors are their own change, never mixed with features.
2. A test for each fix.
3. Review by the `code-reviewer` agent (and `ui-reviewer` for anything in `ui/`) before the pull request.
4. Pull request; the Windows checks must pass before merging.
5. Releases: the `/release` skill (tags like `v1.16`, lowercase v; the version comes from the tag, nothing in the code is bumped).

## Writing style for user-facing text

Plain English for players, not developers: short sentences, no jargon ("launcher file is behind", not "outdated ugc descriptor"). The README is the manual; update it in the same change when behaviour changes, including "Known limits".

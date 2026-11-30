# Ideas for later

Ideas that came up but aren't built yet. Nothing here is promised; it's a place to remember them.

## Fix & Play (wanted, after getting used to the app)

A **Fix & Play** button, plus an optional desktop shortcut, that in one go:

1. puts the launcher back to `"gog"` if a game update reset it (when that option is on),
2. creates and updates the ugc mod files,
3. then starts Hearts of Iron IV.

Launching the game through it would mean never having to remember to open the checker after a game update.

XX: warn when a mod's descriptor lists another mod it needs that isn't downloaded. Low priority: most HOI4 mods don't use dependencies, apart from big overhauls.
## Switching mods on and off (in progress)

1. **Read-only first**: read the Paradox launcher's database (`launcher-v2.sqlite`) and show which mods are on in the active playset, with a "Turned on" filter. Never writes.
2. **Then switching**: turn mods on and off in the active playset, only while the launcher is closed, with a backup and undo, refusing if the database doesn't look exactly as expected.

## Playset viewer and creator (wanted, after switching mods on and off)

See every playset and which mods are in each; create playsets and add or remove mods from them. Builds on the switching work above (same database, same safety rules).

## Other ideas

- **Missing dependencies**: warn when a mod's descriptor lists another mod it needs that isn't downloaded. Low priority: most HOI4 mods don't use dependencies, apart from big overhauls.

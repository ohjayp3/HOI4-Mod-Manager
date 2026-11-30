# Ideas for later

Ideas that came up but aren't built yet. Nothing here is promised; it's a place to remember them.

## Fix & Play (wanted, after getting used to the app)

A **Fix & Play** button, plus an optional desktop shortcut, that in one go:

1. puts the launcher back to `"gog"` if a game update reset it (when that option is on),
2. creates and updates the ugc mod files,
3. then starts Hearts of Iron IV.

Launching the game through it would mean never having to remember to open the checker after a game update.

XX: warn when a mod's descriptor lists another mod it needs that isn't downloaded. Low priority: most HOI4 mods don't use dependencies, apart from big overhauls.
## Next up: playset viewer and creator

**Before starting:** the user tries v1.6 on their PC and confirms that it shows their playset correctly (its name, which mods are turned on) and that turning a mod off in the app shows as off in the launcher. If anything is wrong, fix the reading/switching first (History → Activity log has the details).

Then build: see every playset and which mods are in each; create playsets; add mods to a playset and remove them; change the load order. It builds on the switching work (same database, same safety rules: launcher closed, backup first, one transaction, refuse if anything differs from what was shown, undo in History).

## Done

- **Switching mods on and off** (v1.5 read-only view, v1.6 switching with backup and undo).

## Other ideas

- **Missing dependencies**: warn when a mod's descriptor lists another mod it needs that isn't downloaded. Low priority: most HOI4 mods don't use dependencies, apart from big overhauls.

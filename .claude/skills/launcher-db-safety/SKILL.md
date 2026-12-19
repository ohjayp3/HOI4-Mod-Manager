---
name: launcher-db-safety
description: Safety rules for reading or writing the Paradox launcher's database (launcher-v2.sqlite). Use whenever a change touches playsets, read_playsets, set_playset_mods, undo_playset_change, _PLAYSET_SCHEMA, the playset backups, or any SQL in hoi4_ugc.py.
user-invocable: false
---

# Working with the launcher's database

`launcher-v2.sqlite` (or the open beta's database) belongs to the Paradox launcher. Its layout is undocumented and can change in any launcher update, and players lose their playsets if it's damaged. Every rule below already holds in the code; a change must keep all of them.

## Reading

- Never read the live file directly. `read_playsets` copies the database first and reads the copy, so the launcher's files are never locked or changed.
- If the layout differs from what's expected, say so and log what was found (Activity log); don't guess.

## Writing (`set_playset_mods`)

1. **Launcher closed.** `check_launcher_closed()` runs first. "Couldn't tell" counts as open (`launcherUnknown`). The launcher keeps its own copy while open and writes it back on close, so changes made meanwhile are lost.
2. **Same database the user saw.** Refuse if `database_name` differs (normal vs open beta launcher).
3. **Known layout only.** Every table and column in `_PLAYSET_SCHEMA` must exist, and there must be no triggers on `playsets_mods`. Otherwise refuse with code `layout` and change nothing. If a feature needs a new column, add it to `_PLAYSET_SCHEMA` so the check covers it.
4. **One transaction, `BEGIN IMMEDIATE`**, with `timeout=2` and `isolation_level=None`. Any exception rolls back.
5. **Re-check inside the transaction.** The playset must still exist, each mod must be in it exactly once, and each mod's state must match what the user saw. Otherwise refuse with `changed` (undo passes `skip_changed=True` and lists skipped mods instead).
6. **Full backup before the first UPDATE**, taken by SQLite's backup API while the write lock is held (`_backup_database`), into `mod/ugc_backups/playsets/<record>.sqlite.bak`. Only the newest `MAX_PLAYSET_DB_BACKUPS` (10) are kept.
7. **Touch only `enabled`** of the named mods in the named playset (`UPDATE ... WHERE playsetId = ? AND modId = ?`), keep the value's original type (`_like`), and check `rowcount == 1`.
8. **Write an undo record** after commit, and list it in History. Undo goes through the same function, so it gets the same checks.
9. **Parameters, never string-built SQL**, for values. Table names in `PRAGMA table_info(...)` come only from `_PLAYSET_SCHEMA`.

## Testing

- Use `tests/launcher_db.py` to build a fake database in a temp folder. Never point a test, script or command at a real `launcher-v2.sqlite`.
- For each new refusal path, add a test showing the database bytes are unchanged afterwards (see the `read_bytes()` comparisons in `tests/test_app.py`).
- Real-launcher behaviour is only confirmed on a real PC. List what needs real-PC testing in `docs/IDEAS.md` under "Start here".

## Before going further

New write features (choosing the active playset, creating playsets, adding mods, load order) are larger risks than switching a mod. Check `docs/IDEAS.md` for the agreed order and scope first.

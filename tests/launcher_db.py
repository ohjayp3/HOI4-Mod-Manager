"""A small database laid out like the Paradox launcher's (launcher-v2.sqlite), for tests.

The layout matches what the launcher uses (as read by community tools and shown on the
Paradox forum): playsets, playsets_mods and mods tables.
"""

import sqlite3
import uuid
from pathlib import Path


def make_launcher_db(user_dir, playsets, mods, wal=False):
    """``playsets``: [(name, active, [(registry_id, enabled), ...])]; ``mods``: {registry_id: display name}.

    Returns the open connection when ``wal`` is True (so its changes stay in the -wal file), else None.
    """
    path = Path(user_dir) / "launcher-v2.sqlite"
    con = sqlite3.connect(str(path))
    if wal:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
    con.executescript("""
        CREATE TABLE mods (id char(36) PRIMARY KEY, steamId VARCHAR(255), gameRegistryId TEXT, displayName TEXT,
                           status VARCHAR(255), source VARCHAR(255));
        CREATE TABLE playsets (id char(36) PRIMARY KEY, name VARCHAR(255) NOT NULL, isActive BOOLEAN,
                               loadOrder VARCHAR(255));
        CREATE TABLE playsets_mods (playsetId char(36) NOT NULL REFERENCES playsets(id) ON DELETE CASCADE,
                                    modId char(36) NOT NULL REFERENCES mods(id) ON DELETE CASCADE,
                                    enabled BOOLEAN DEFAULT '1', position INTEGER);
    """)
    ids = {}
    for registry_id, name in mods.items():
        ids[registry_id] = str(uuid.uuid4())
        con.execute("INSERT INTO mods (id, gameRegistryId, displayName, status, source) VALUES (?, ?, ?, 'ready_to_play', 'steam')",
                    (ids[registry_id], registry_id, name))
    for name, active, entries in playsets:
        pid = str(uuid.uuid4())
        con.execute("INSERT INTO playsets (id, name, isActive, loadOrder) VALUES (?, ?, ?, 'custom')", (pid, name, 1 if active else 0))
        for position, (registry_id, enabled) in enumerate(entries):
            con.execute("INSERT INTO playsets_mods (playsetId, modId, enabled, position) VALUES (?, ?, ?, ?)",
                        (pid, ids[registry_id], 1 if enabled else 0, position))
    con.commit()
    if wal:
        return con
    con.close()
    return None

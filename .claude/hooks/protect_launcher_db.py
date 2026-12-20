"""Claude Code PreToolUse hook: keep Claude away from the real Paradox launcher database.

Blocks (exit code 2) an edit or write of a launcher-v2*.sqlite file, and any shell command that
names a path to one (".../launcher-v2.sqlite") or the launcher's user folder ("Paradox Interactive"
together with the database name). Merely mentioning the name, as in `grep launcher-v2.sqlite
hoi4_ugc.py`, is fine.

The only exception is a database file that is itself inside a tests folder (the fake databases the
tests build). Each mention of the database is judged on its own path, with any ".." worked out
first, so a command that also happens to mention tests/ (`python -m unittest tests/... && sqlite3
<real database>`) is still blocked, and so is "tests/../launcher-v2.sqlite".

The app's own code and tests are unaffected: this only checks what Claude itself is about to run
or write.
"""
import json
import posixpath
import re
import sys

DATABASE = re.compile(r"launcher-v2[\w.-]*\.sqlite", re.IGNORECASE)
DATABASE_PATH = re.compile(r"[/\\~]launcher-v2[\w.-]*\.sqlite", re.IGNORECASE)
USER_FOLDER =re.compile(r"Paradox Interactive", re.IGNORECASE)
# A shell word: a quoted string (which may hold spaces) or a run of other characters.
WORD = re.compile(r"\"[^\"]*\"|'[^']*'|[^\s\"';&|<>()]+")


def _parts(path: str) -> list:
    """The folders of ``path`` with "." and ".." worked out, lower-case, "/" or "\\" alike."""
    normal = posixpath.normpath(path.strip("\"'").replace("\\", "/"))
    return [p.lower() for p in normal.split("/") if p]


def in_tests(path: str) -> bool:
    """True when the database file ``path`` names is inside a tests folder (and not in the launcher's
    user folder, which could only be the real thing)."""
    parts = _parts(path)
    folders = parts[:-1]
    return "tests" in folders and "paradox interactive" not in folders


def names_path(word: str) -> bool:
    """True when the database name in ``word`` comes with a folder (``x/launcher-v2.sqlite``, ``~``)."""
    return bool(DATABASE_PATH.search(word))


def risky_command(command: str) -> bool:
    mentions = [w for w in WORD.findall(command) if DATABASE.search(w)]
    if not mentions:
        return False
    user_folder = bool(USER_FOLDER.search(command))
    for word in mentions:
        if in_tests(word):
            continue
        if user_folder or names_path(word):
            return True
    return False


def risky_file(path: str) -> bool:
    return bool(DATABASE.search(path)) and not in_tests(path)


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    tool = event.get("tool_name", "")
    data = event.get("tool_input") or {}
    if tool == "Bash":
        risky = risky_command(str(data.get("command") or ""))
    else:
        risky = risky_file(str(data.get("file_path") or data.get("notebook_path") or ""))
    if not risky:
        return 0
    print("Blocked: this touches the Paradox launcher's database (launcher-v2.sqlite). "
          "Never run or write anything against the real one; use tests/launcher_db.py to build a "
          "fake database in a temp folder instead. If the user really wants this, they can run it themselves.",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

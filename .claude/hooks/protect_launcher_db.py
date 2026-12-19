"""Claude Code PreToolUse hook: keep Claude away from the real Paradox launcher database.

Blocks (exit code 2) an edit or write of a launcher-v2*.sqlite file, and any shell command that
names a path to one (".../launcher-v2.sqlite") or the launcher's user folder ("Paradox Interactive"
together with the database name), unless it is about the test files in tests/. Merely mentioning
the name, as in `grep launcher-v2.sqlite hoi4_ugc.py`, is fine. The app's own code and tests are
unaffected: this only checks what Claude itself is about to run or write.
"""
import json
import re
import sys

DATABASE = re.compile(r"launcher-v2[\w.-]*\.sqlite", re.IGNORECASE)
DATABASE_PATH = re.compile(r"[/\\~]launcher-v2[\w.-]*\.sqlite", re.IGNORECASE)
USER_FOLDER = re.compile(r"Paradox Interactive", re.IGNORECASE)
TESTS = re.compile(r"(^|[\s\"'/\\])tests[/\\]")


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    tool = event.get("tool_name", "")
    data = event.get("tool_input") or {}
    if tool == "Bash":
        text = str(data.get("command") or "")
        risky = bool(DATABASE_PATH.search(text) or (DATABASE.search(text) and USER_FOLDER.search(text)))
    else:
        text = str(data.get("file_path") or data.get("notebook_path") or "")
        risky = bool(DATABASE.search(text))
    if not risky or TESTS.search(text):
        return 0
    print("Blocked: this touches the Paradox launcher's database (launcher-v2.sqlite). "
          "Never run or write anything against the real one; use tests/launcher_db.py to build a "
          "fake database in a temp folder instead. If the user really wants this, they can run it themselves.",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

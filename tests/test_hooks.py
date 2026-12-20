"""Tests for the Claude Code hook that keeps Claude away from the real launcher database
(.claude/hooks/protect_launcher_db.py). The hook is run the way Claude Code runs it: the event as
JSON on standard input, exit code 2 to block."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude" / "hooks" / "protect_launcher_db.py"
REAL = "C:/Users/me/Documents/Paradox Interactive/Hearts of Iron IV/launcher-v2.sqlite"
REAL_WIN = r"C:\Users\me\Documents\Paradox Interactive\Hearts of Iron IV\launcher-v2.sqlite"


def run_hook(tool: str, **tool_input: str) -> int:
    event = json.dumps({"tool_name": tool, "tool_input": tool_input})
    return subprocess.run([sys.executable, "-I", str(HOOK)], input=event, capture_output=True,
                          text=True, timeout=30).returncode


class LauncherDatabaseHookTests(unittest.TestCase):
    def assertBlocked(self, tool: str, **tool_input: str) -> None:
        self.assertEqual(run_hook(tool, **tool_input), 2, f"should be blocked: {tool_input}")

    def assertAllowed(self, tool: str, **tool_input: str) -> None:
        self.assertEqual(run_hook(tool, **tool_input), 0, f"should be allowed: {tool_input}")

    def test_command_on_the_real_database_is_blocked(self):
        self.assertBlocked("Bash", command=f'sqlite3 "{REAL}" "DELETE FROM playsets"')
        self.assertBlocked("Bash", command=f'sqlite3 "{REAL_WIN}" .dump')
        self.assertBlocked("Bash", command="sqlite3 ~/launcher-v2.sqlite .tables")

    def test_mentioning_tests_elsewhere_in_the_command_does_not_unblock_it(self):
        # The bypass this test was written for: "tests/" anywhere used to allow the whole command.
        self.assertBlocked("Bash", command=f'python -m unittest tests/test_app.py && sqlite3 "{REAL}" "DELETE FROM playsets"')
        self.assertBlocked("Bash", command=f'cp tests/launcher_db.py "{REAL}"')

    def test_dot_dot_out_of_a_tests_folder_is_blocked(self):
        self.assertBlocked("Bash", command="sqlite3 tests/../launcher-v2.sqlite .tables")
        self.assertBlocked("Write", file_path="C:/Users/me/Documents/Paradox Interactive/Hearts of Iron IV/tests/../launcher-v2.sqlite")
        self.assertBlocked("Edit", file_path="/repo/tests/../../launcher-v2.sqlite")

    def test_a_tests_folder_inside_the_launcher_folder_is_not_a_test_file(self):
        self.assertBlocked("Write", file_path="C:/Users/me/Documents/Paradox Interactive/Hearts of Iron IV/tests/launcher-v2.sqlite")

    def test_user_folder_with_a_bare_database_name_is_blocked(self):
        self.assertBlocked("Bash", command='cd "C:/Users/me/Documents/Paradox Interactive/Hearts of Iron IV" && sqlite3 launcher-v2.sqlite .dump')

    def test_writing_the_real_database_is_blocked(self):
        self.assertBlocked("Write", file_path=REAL)
        self.assertBlocked("Edit", file_path=REAL_WIN)

    def test_test_databases_and_plain_mentions_are_allowed(self):
        self.assertAllowed("Bash", command="sqlite3 tests/data/launcher-v2.sqlite .tables")
        self.assertAllowed("Write", file_path="/home/me/repo/tests/data/launcher-v2.sqlite")
        self.assertAllowed("Bash", command="grep -n launcher-v2.sqlite hoi4_ugc.py")
        self.assertAllowed("Bash", command='grep -rn "launcher-v2.sqlite" tests/ hoi4_ugc.py')
        self.assertAllowed("Bash", command="python -m unittest discover -s tests -q")
        self.assertAllowed("Edit", file_path="/home/me/repo/hoi4_ugc.py")


if __name__ == "__main__":
    unittest.main()

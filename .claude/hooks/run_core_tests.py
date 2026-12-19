"""Claude Code PostToolUse hook: after an edit to hoi4_ugc.py, run the core tests (about 4 s).

Reads the hook's JSON from stdin. Does nothing for other files. If a test fails, exits with
code 2 so Claude sees the failure and fixes it; the edit itself is kept either way.
"""
import json
import os
import subprocess
import sys


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    path = str((event.get("tool_input") or {}).get("file_path") or "").replace("\\", "/")
    if not path.endswith("hoi4_ugc.py"):
        return 0
    root = os.environ.get("CLAUDE_PROJECT_DIR") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        result = subprocess.run([sys.executable, "-m", "unittest", "tests.test_hoi4_ugc", "-q"], cwd=root,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    except subprocess.TimeoutExpired:
        print("Core tests took over 2 minutes and were stopped.", file=sys.stderr)
        return 2
    output = result.stdout.decode("utf-8", "replace")
    if result.returncode == 0:
        return 0
    lines = output.strip().splitlines()
    print("Core tests (tests.test_hoi4_ugc) failed after this edit:\n" + "\n".join(lines[-40:]), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

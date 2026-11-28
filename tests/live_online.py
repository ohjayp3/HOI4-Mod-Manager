"""Ask the real Steam Workshop and GitHub services once (run in CI, which has internet).

The unit tests use fake servers; this checks that the real answers still look the way
the checker expects. It sends only a public workshop id and reads public release data.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hoi4_ugc as core  # noqa: E402

KAISERREICH = "1521695605"  # a long-standing public HOI4 workshop mod


def attempt(what, fn, tries=3):
    for n in range(1, tries + 1):
        try:
            return fn()
        except core.OnlineError as exc:
            print(f"{what}: try {n} failed: {exc}")
            if n == tries or exc.status == 404:
                raise
            time.sleep(5 * n)


def main() -> int:
    found = attempt("Steam", lambda: core.fetch_workshop_details([KAISERREICH, "1"]))
    print("Steam:", found)
    item = found.get(KAISERREICH)
    assert item is not None, "Steam's answer didn't include the mod asked about"
    assert item["result"] == 1, f"expected a live item, got result {item['result']}"
    assert isinstance(item["time_updated"], int) and item["time_updated"] > 1_500_000_000, item
    assert core.update_state(item, item["time_updated"], None)[0] == "current"
    assert core.update_state(item, item["time_updated"] - 10, None)[0] == "update"

    try:
        release = attempt("GitHub", core.fetch_latest_release)
    except core.OnlineError as exc:
        if exc.status != 404:
            raise
        # Without signing in, GitHub answers 404 for a private project, so the app can't see releases.
        print(f"::warning::Checker update notice can't work while the project is private: {exc}")
        print("Live Steam check OK (GitHub release check skipped)")
        return 0
    print("GitHub:", release)
    assert core.version_numbers(release["version"]), release
    assert release["url"].startswith(core.RELEASES_PAGE), release
    print("Live online checks OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())

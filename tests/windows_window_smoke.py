"""Windows CI test: start the app the normal way (a real Edge app window).

    python tests/windows_window_smoke.py dist\\HOI4WorkshopChecker.exe

Checks that the window opens and loads the page, that the app keeps running
while the window is open, and that it stops (and cleans up its temporary
browser profile) after the window is closed.
"""

import glob
import http.client
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROFILE_PREFIX = "hoi4-workshop-checker-"


def edge_app_processes():
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe'\" | "
         "Where-Object { $_.CommandLine -like '*--app=http://127.0.0.1*' } | "
         "Select-Object -ExpandProperty ProcessId"],
        capture_output=True, text=True)
    return [int(p) for p in out.stdout.split() if p.strip().isdigit()]


def profiles():
    return set(glob.glob(os.path.join(tempfile.gettempdir(), PROFILE_PREFIX + "*")))


def main(cmd):
    before = profiles()
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ws, md = td / "ws", td / "mod"
        (ws / "123").mkdir(parents=True)
        md.mkdir()
        (ws / "123" / "descriptor.mod").write_text('name="Window Test"\n', encoding="utf-8")
        url_file = td / "url.txt"
        proc = subprocess.Popen(cmd + ["--workshop-dir", str(ws), "--mod-dir", str(md), "--url-file", str(url_file)])
        try:
            for _ in range(300):
                if url_file.exists() and url_file.read_text():
                    break
                time.sleep(0.1)
            url = url_file.read_text()
            port = int(url.split(":")[2].split("/")[0])

            time.sleep(20)  # give Edge time to start and load the page
            pids = edge_app_processes()
            assert pids, "FAIL: no Edge/Chrome app window was started"
            print(f"PASS  app window started (process {pids[0]})")

            # The window has used the one-time link, so it no longer works for anyone else.
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/?t=" + url.split("t=")[1])
            status = conn.getresponse().status
            conn.close()
            assert status == 403, f"FAIL: the window did not load the page (link still unused, status {status})"
            print("PASS  the window loaded the page")

            time.sleep(15)
            assert proc.poll() is None, "FAIL: the app stopped while its window was open"
            print("PASS  app keeps running while the window is open")

            subprocess.run(["taskkill", "/F", "/T"] + sum((["/PID", str(p)] for p in pids), []),
                           capture_output=True)
            closed = time.time()
            proc.wait(timeout=60)
            print(f"PASS  app stopped {time.time() - closed:.1f}s after the window closed (exit {proc.returncode})")
            assert proc.returncode == 0
            left = profiles() - before
            assert not left, f"FAIL: temporary browser profile left behind: {left}"
            print("PASS  temporary browser profile removed")
        finally:
            if proc.poll() is None:
                proc.kill()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    main(sys.argv[1:])

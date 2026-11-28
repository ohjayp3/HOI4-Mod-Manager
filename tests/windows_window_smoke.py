"""Windows CI test: start the app the normal way (a real Edge app window).

    python tests/windows_window_smoke.py dist\\HOI4WorkshopChecker.exe

Checks that the window opens and loads the page, that the app keeps running
while the window is open, and that it stops (and cleans up its temporary
browser profile) after the window is closed. On failure it prints the app's
diagnostic log and what is still running, to make the cause visible.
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


def powershell(command):
    return subprocess.run(["powershell", "-NoProfile", "-Command", command],
                          capture_output=True, text=True).stdout


def browser_processes(match):
    """(pid, command line) of Edge/Chrome processes whose command line contains `match`."""
    out = powershell(
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe'\" | "
        "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
    found = []
    for line in out.splitlines():
        pid, _, cmd = line.partition("\t")
        if match in cmd and pid.strip().isdigit():
            found.append((int(pid), cmd))
    return found


def profiles():
    # Browser profiles are folders; the folder picker's temporary result files are not.
    return {p for p in glob.glob(os.path.join(tempfile.gettempdir(), PROFILE_PREFIX + "*")) if os.path.isdir(p)}


def wait_until(condition, timeout, step=0.5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(step)
    return False


def link_used(url):
    """True once the window has used the one-time link (it then answers 403 to anyone else).

    Only call this after the window has had time to load: an unused link would be used up by this check.
    """
    port = int(url.split(":")[2].split("/")[0])
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/?t=" + url.split("t=")[1])
    status = conn.getresponse().status
    conn.close()
    return status == 403


def main(cmd):
    before = profiles()
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ws, md = td / "ws", td / "mod"
        (ws / "123").mkdir(parents=True)
        md.mkdir()
        (ws / "123" / "descriptor.mod").write_text('name="Window Test"\n', encoding="utf-8")
        url_file, log_file = td / "url.txt", td / "app.log"
        proc = subprocess.Popen(cmd + ["--workshop-dir", str(ws), "--mod-dir", str(md),
                                       "--url-file", str(url_file), "--log-file", str(log_file)])
        url = ""
        ok = False
        try:
            assert wait_until(lambda: url_file.exists(), 30), "FAIL: the app never wrote its address"
            url = url_file.read_text()
            port = url.split(":")[2].split("/")[0]

            assert wait_until(lambda: browser_processes("--app=http://127.0.0.1:" + port), 60), \
                "FAIL: no Edge/Chrome app window was started"
            pids = [pid for pid, _ in browser_processes("--app=http://127.0.0.1:" + port)]
            print(f"PASS  app window started (browser process {pids})")

            # Wait until the app's log says the window connected, then confirm the link was used.
            assert wait_until(lambda: log_file.exists() and "window connected" in log_file.read_text(), 60), \
                "FAIL: the window never connected to the app"
            assert link_used(url), "FAIL: the start-up link was not used by the window"
            print("PASS  the window loaded the page and connected")

            time.sleep(10)
            assert proc.poll() is None, "FAIL: the app stopped while its window was open"
            print("PASS  app keeps running while the window is open")

            for pid in pids:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
            closed = time.time()
            proc.wait(timeout=60)
            print(f"PASS  app stopped {time.time() - closed:.1f}s after the window closed (exit {proc.returncode})")
            assert proc.returncode == 0
            left = profiles() - before
            assert not left, f"FAIL: temporary browser profile left behind: {left}"
            print("PASS  temporary browser profile removed")
            ok = True
        finally:
            if not ok:
                print("\n--- app log ---")
                print(log_file.read_text(encoding="utf-8") if log_file.exists() else "(no log)")
                print("--- browser processes still running for this test ---")
                port = url.split(":")[2].split("/")[0] if url else "?"
                for pid, line in browser_processes(PROFILE_PREFIX) + browser_processes("127.0.0.1:" + port):
                    print(pid, line[:300])
                print("--- connections to the app ---")
                print(powershell(f"Get-NetTCPConnection -LocalPort {port} -ErrorAction SilentlyContinue | "
                                 "Format-Table -AutoSize LocalPort,RemotePort,State,OwningProcess | Out-String"))
            if proc.poll() is None:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    main(sys.argv[1:])

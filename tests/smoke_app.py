"""Smoke test for a built app (or the script): start, load the page, check, fix, stop.

    python tests/smoke_app.py dist/HOI4WorkshopChecker.exe
    python tests/smoke_app.py python hoi4_ugc_app.pyw

No browser is needed: the test plays the part of the window.
"""

import http.client
import json
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def main(cmd):
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        ws, md = td / "ws", td / "mod"
        (ws / "123").mkdir(parents=True)
        md.mkdir()
        (ws / "123" / "descriptor.mod").write_text('name="Smoke Test Mod – Österreich"\n', encoding="utf-8")
        url_file = td / "url.txt"
        proc = subprocess.Popen(cmd + ["--no-window", "--workshop-dir", str(ws), "--mod-dir", str(md),
                                       "--url-file", str(url_file)])
        try:
            for _ in range(300):
                if url_file.exists() and url_file.read_text():
                    break
                time.sleep(0.1)
            else:
                raise SystemExit("FAIL: the app never wrote its address")
            url = url_file.read_text()
            port = int(url.split(":")[2].split("/")[0])
            code = url.split("t=")[1]

            def req(method, path, body=None, cookie=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                headers = {"X-HOI4-Checker": "1"}
                if cookie:
                    headers["Cookie"] = cookie
                data = None
                if body is not None:
                    data = json.dumps(body).encode()
                    headers["Content-Type"] = "application/json"
                conn.request(method, path, body=data, headers=headers)
                res = conn.getresponse()
                raw = res.read()
                conn.close()
                return res, raw

            res, _ = req("GET", f"/?t={code}")
            assert res.status == 303, res.status
            cookie = res.getheader("Set-Cookie").split(";")[0]
            res, page = req("GET", "/", cookie=cookie)
            assert res.status == 200 and b"Workshop Checker" in page and b'rel="icon"' in page, "page not served"
            folders = {"workshopDirs": [str(ws)], "modDir": str(md)}
            res, raw = req("POST", "/api/check", folders, cookie)
            check = json.loads(raw)
            assert res.status == 200 and check["counts"] == {"missing": 1}, raw
            res, raw = req("POST", "/api/apply", {**folders, "checkId": check["checkId"]}, cookie)
            assert res.status == 200 and json.loads(raw)["counts"] == {"ok": 1}, raw
            text = (md / "ugc_123.mod").read_text(encoding="utf-8")
            assert "Österreich" in text and 'remote_file_id="123"' in text, text
            print("PASS  page served, check and fix work")

            sock = socket.create_connection(("127.0.0.1", port))
            sock.sendall((f"POST /api/presence HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nCookie: {cookie}\r\n"
                          "X-HOI4-Checker: 1\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}")
                         .encode())
            time.sleep(2)
            assert proc.poll() is None, "app stopped while its window was open"
            sock.close()
            closed = time.time()
            proc.wait(timeout=40)
            print(f"PASS  stopped {time.time() - closed:.1f}s after the window closed (exit {proc.returncode})")
            assert proc.returncode == 0
        finally:
            if proc.poll() is None:
                proc.kill()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    main(sys.argv[1:])

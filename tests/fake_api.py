"""A tiny local web server that plays Steam's or GitHub's part in the online-check tests."""

import http.server
import json
import threading
from urllib.parse import parse_qs


class FakeApi:
    """A tiny local web server that plays Steam's or GitHub's part in tests."""

    def __init__(self, reply):
        self.reply = reply  # function(path, body) -> (status, bytes)
        self.requests = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("ascii") if length else ""
                fake.requests.append((self.command, self.path, body, dict(self.headers)))
                status, data = fake.reply(self.path, body)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _answer

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def steam_reply(items):
    """A Steam GetPublishedFileDetails answer for the ids asked about, from ``items`` {id: (result, time)}."""

    def reply(path, body):
        form = parse_qs(body)
        asked = [form[k][0] for k in sorted(form, key=lambda k: (len(k), k)) if k.startswith("publishedfileids")]
        details = [{"publishedfileid": wid, "result": items.get(wid, (9, 0))[0], "time_updated": items.get(wid, (9, 0))[1],
                    "title": f"Mod {wid}"} for wid in asked]
        return 200, json.dumps({"response": {"result": 1, "resultcount": len(details),
                                             "publishedfiledetails": details}}).encode()
    return reply


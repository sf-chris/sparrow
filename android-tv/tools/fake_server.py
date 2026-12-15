"""A stand-in Sparrow server for trying the TV app on an emulator.

    python tools/fake_server.py --port 8765 --media /tmp/sparrow-tv-media

It speaks the TV half of the screen API (start, wait, state, app) and serves
the files in --media (`video.mp4`, `subs.vtt`, an `hls/` listing) with ranges.
A test drives it over plain HTTP:

    POST /test/pair      {"name": "Chris"}       connect someone to the TV
    POST /test/push      {"type": "play", ...}   send the TV a command
    GET  /test/reports                           every state the TV sent
    GET  /test/screen                            the TV's code, people, token

The emulator reaches the host at 10.0.2.2.
"""

import argparse
import json
import mimetypes
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LOCK = threading.Condition()
SCREEN = {"token": None, "code": "", "people": [], "commands": [], "seq": 0}
REPORTS = []
MEDIA = Path(".")
APP_VERSION = 1


def new_code():
    return "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if "/screen/wait" not in self.path:
            print(time.strftime("%H:%M:%S"), self.command, self.path, flush=True)

    def body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}") if length else {}

    def send_json(self, data, status=200):
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def authorised(self):
        given = self.headers.get("Authorization", "")
        return SCREEN["token"] and given == "Screen " + SCREEN["token"]

    def welcome(self):
        return {"id": "tv1", "code": SCREEN["code"], "code_expires": time.time() + 900, "people": SCREEN["people"]}

    def do_POST(self):
        path = self.path.split("?")[0]
        data = self.body()
        if path == "/api/v1/screen/start":
            with LOCK:
                out = {}
                if not data.get("token") or data["token"] != SCREEN["token"]:
                    SCREEN.update(token="scr_" + secrets.token_urlsafe(16), code=new_code(), people=[])
                    out["token"] = SCREEN["token"]
                SCREEN["abilities"] = data.get("abilities")
                return self.send_json({**out, **self.welcome()})
        if path == "/api/v1/screen/state":
            if not self.authorised():
                return self.send_json({"detail": "This TV needs a new code."}, 401)
            with LOCK:
                REPORTS.append({**data, "at": time.time()})
            return self.send_json({"saved": True})
        if path == "/test/pair":
            with LOCK:
                SCREEN["people"].append(data.get("name", "Chris"))
                SCREEN["code"] = new_code()
                self.push({"type": "people"})
            return self.send_json({"ok": True})
        if path == "/test/push":
            with LOCK:
                self.push(data)
            return self.send_json({"ok": True, "seq": SCREEN["seq"]})
        if path == "/test/forget":
            with LOCK:
                SCREEN.update(token=None)
            return self.send_json({"ok": True})
        self.send_json({"detail": "Not found"}, 404)

    def push(self, command):
        SCREEN["seq"] += 1
        SCREEN["commands"].append({**command, "seq": SCREEN["seq"]})
        SCREEN["commands"] = SCREEN["commands"][-20:]
        LOCK.notify_all()

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/api/v1/screen/wait":
            if not self.authorised():
                return self.send_json({"detail": "This TV needs a new code."}, 401)
            after = int(dict(p.split("=") for p in query.split("&") if "=" in p).get("after", 0))
            end = time.time() + 25
            with LOCK:
                while True:
                    commands = [c for c in SCREEN["commands"] if c["seq"] > after]
                    left = end - time.time()
                    if commands or left <= 0:
                        break
                    LOCK.wait(left)
                return self.send_json({"commands": commands, "seq": SCREEN["seq"], **self.welcome()})
        if path == "/api/v1/tv/app":
            return self.send_json({"version": APP_VERSION, "url": "/api/v1/tv/sparrow-tv.apk"})
        if path == "/api/v1/tv/sparrow-tv.apk":
            return self.file(MEDIA / "sparrow-tv.apk")
        if path == "/test/reports":
            with LOCK:
                return self.send_json(REPORTS)
        if path == "/test/screen":
            with LOCK:
                return self.send_json({k: v for k, v in SCREEN.items() if k != "commands"})
        if path.startswith("/media/"):
            return self.file(MEDIA / path[len("/media/"):])
        self.send_json({"detail": "Not found"}, 404)

    def file(self, target: Path):
        target = target.resolve()
        if MEDIA.resolve() not in target.parents or not target.is_file():
            return self.send_json({"detail": "Not found"}, 404)
        size = target.stat().st_size
        kind = {".apk": "application/vnd.android.package-archive", ".vtt": "text/vtt", ".m3u8": "application/vnd.apple.mpegurl", ".m4s": "video/iso.segment"}.get(
            target.suffix, mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        )
        start, end = 0, size - 1
        ranged = self.headers.get("Range", "")
        if ranged.startswith("bytes="):
            first, _, last = ranged[6:].partition("-")
            start = int(first) if first else size - int(last)
            end = int(last) if first and last else size - 1
        self.send_response(206 if ranged else 200)
        self.send_header("Content-Type", kind)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if ranged:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with target.open("rb") as handle:
            handle.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = handle.read(min(65536, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--media", default="/tmp/sparrow-tv-media")
    parser.add_argument("--app-version", type=int, default=1)
    args = parser.parse_args()
    MEDIA = Path(args.media)
    APP_VERSION = args.app_version
    print(f"Fake Sparrow on :{args.port}, media from {MEDIA}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()

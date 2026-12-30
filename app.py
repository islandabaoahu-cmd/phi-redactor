#!/usr/bin/env python3
"""PHI Redactor - local web app.

Runs a tiny web page ONLY on this computer (http://127.0.0.1). Nothing is
uploaded anywhere: the page just tells this program which file on your Mac
to read, and the redacted copy is saved next to the original.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from phi_redactor import __version__  # noqa: E402
from phi_redactor.core import load_config  # noqa: E402
from phi_redactor.formats import process, RedactError, SUPPORTED  # noqa: E402

STATE = {"pending": [], "last": time.time(), "last_poll": 0}
IDLE_SECONDS = 2 * 60 * 60  # quit by itself after 2 hours of no use
PAGE = open(os.path.join(HERE, "phi_redactor", "page.html"), encoding="utf-8").read()


def pick_file_mac():
    """Native macOS 'Choose a file' window (runs locally via AppleScript)."""
    script = ('set f to choose file with prompt "Choose a spreadsheet, CSV, Word, PDF or picture file to redact"\n'
              'return POSIX path of f')
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=600)
    except FileNotFoundError:
        return None, "The file picker only works on a Mac. Paste the file's full path instead."
    except subprocess.TimeoutExpired:
        return None, None
    if r.returncode != 0:
        return None, None  # user pressed Cancel
    return r.stdout.strip(), None


class Handler(BaseHTTPRequestHandler):
    server_version = "PHIRedactor/" + __version__

    def log_message(self, *a):
        pass  # never log requests: file paths could contain names

    def _ok_origin(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        if self.path.startswith("/api/") and self.headers.get("X-PHI") != "1":
            return False  # blocks other websites from talking to this app
        return True

    def _send(self, code, body, ctype="application/json"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype if ctype.startswith("image/") else ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, default=str))

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        raw = self.rfile.read(n).decode("utf-8")
        ctype = self.headers.get("Content-Type", "")
        if "application/x-www-form-urlencoded" in ctype:
            from urllib.parse import parse_qs
            return {k: v[0] for k, v in parse_qs(raw).items()}
        return json.loads(raw or "{}")

    def do_GET(self):
        STATE["last"] = time.time()
        if not self._ok_origin():
            return self._send(403, "Forbidden", "text/plain")
        path = urlparse(self.path).path
        if path == "/":
            return self._send(200, PAGE, "text/html")
        if path == "/assets/island_aba_logo.png":
            with open(os.path.join(HERE, "phi_redactor", "island_aba_logo.png"), "rb") as f:
                return self._send(200, f.read(), "image/png")
        if path == "/api/ping":
            return self._json({"app": "phi-redactor", "version": __version__,
                               "page_open": time.time() - STATE["last_poll"] < 5})
        if path == "/api/pending":
            STATE["last_poll"] = time.time()
            items, STATE["pending"] = STATE["pending"], []
            return self._json({"paths": items})
        if path == "/api/pick":
            p, err = pick_file_mac()
            return self._json({"path": p, "error": err})
        return self._send(404, "Not found", "text/plain")

    def do_POST(self):
        STATE["last"] = time.time()
        if not self._ok_origin():
            return self._send(403, "Forbidden", "text/plain")
        path = urlparse(self.path).path
        try:
            body = self._body()
            if path in ("/api/upload", "/api/review", "/api/save", "/api/download", "/api/copy", "/api/reset"):
                from phi_redactor import review
                if path == "/api/upload":
                    return self._json(review.upload(body))
                if path == "/api/review":
                    return self._json(review.create_review(body))
                if path == "/api/reset":
                    return self._json(review.reset())
                return self._json(review.release(body, path.rsplit("/", 1)[1]))
            if path == "/api/queue":  # used by the desktop app when a file is dropped on it
                p = body.get("path")
                if p:
                    STATE["pending"].append(p)
                return self._json({"ok": True})
            if path == "/api/analyze":
                rep = process(body["path"], load_config(), body.get("overrides"), write=False, mode=body.get("mode", "phi"))
                rep["path"] = os.path.abspath(os.path.expanduser(body["path"]))
                return self._json(rep)
            if path == "/api/redact":
                rep = process(body["path"], load_config(), body.get("overrides"), write=True, mode=body.get("mode", "phi"))
                rep["output_name"] = os.path.basename(rep["output"])
                return self._json(rep)
            if path == "/api/reveal":
                p = body.get("path")
                if p and os.path.exists(p) and sys.platform == "darwin":
                    subprocess.run(["open", "-R", p])
                return self._json({"ok": True})
            if path == "/api/open":
                p = body.get("path")
                if p and os.path.exists(p) and sys.platform == "darwin":
                    subprocess.run(["open", p])
                return self._json({"ok": True})
            if path == "/api/quit":
                from phi_redactor import review
                review.cleanup()
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
        except PermissionError:
            return self._json({"ok": False, "error": "macOS didn't let PHI Redactor read or save in that folder. "
                               "Open System Settings > Privacy & Security > Files and Folders, find PHI Redactor "
                               "(or Python), and turn on access to that folder. Then try again."}, 200)
        except RedactError as e:
            return self._json({"ok": False, "error": str(e)}, 200)
        except Exception as e:  # keep details out of the page; no values are printed
            tb = traceback.format_exc(limit=3)
            return self._json({"ok": False, "error": "Something went wrong reading this file "
                               f"({type(e).__name__}). Nothing was saved.", "detail": tb.splitlines()[-1]}, 200)
        return self._send(404, "Not found", "text/plain")


def idle_watch(server):
    while True:
        time.sleep(60)
        if time.time() - STATE["last"] > IDLE_SECONDS:
            server.shutdown()
            return


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="open the page in the browser")
    args = ap.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)  # local only, never 0.0.0.0
    threading.Thread(target=idle_watch, args=(server,), daemon=True).start()
    if args.open:
        url = f"http://127.0.0.1:{args.port}/"
        subprocess.Popen(["open", url] if sys.platform == "darwin" else ["xdg-open", url])
    print(f"PHI Redactor running at http://127.0.0.1:{args.port}/ (this computer only)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()

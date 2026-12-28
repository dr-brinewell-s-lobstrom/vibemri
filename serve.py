"""Cartography's local web server. Listens on 127.0.0.1 only; reads, never writes.

    serve.py [project] [--port 1705] [--no-open]

GET /api/browse?dir=     folders under dir, for the folder picker
GET /api/project?path=   the repositories in and under a folder, with their recordings
GET /api/events?path=&repos=a|b&rec=
    One JSON object per line. History first, then {"ready": true}, then new
    events as they happen for as long as the browser stays connected.
    {"reset": true} means history was rewritten under us: discard and start over.
"""
import argparse
import heapq
import json
import os
import string
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from gitcore import HERE, GitError, discover, events, git

STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/map.js": ("map.js", "text/javascript"), "/style.css": ("style.css", "text/css")}
START = ""


def browse(folder):
    if not folder:
        folder = os.path.dirname(START) if START else os.path.expanduser("~")
    folder = os.path.abspath(folder)
    dirs = []
    with os.scandir(folder) as it:
        for e in it:
            try:
                if e.is_dir() and not e.name.startswith((".", "$")):
                    dirs.append({"name": e.name, "path": e.path.replace("\\", "/"),
                                 "git": os.path.exists(os.path.join(e.path, ".git"))})
            except OSError:
                pass
    dirs.sort(key=lambda d: (not d["git"], d["name"].lower()))
    up = os.path.dirname(folder)
    drives = [f"{c}:/" for c in string.ascii_uppercase if os.path.exists(f"{c}:/")] if os.name == "nt" else ["/"]
    return {"dir": folder.replace("\\", "/"), "up": up.replace("\\", "/") if up != folder else None,
            "git": os.path.exists(os.path.join(folder, ".git")), "dirs": dirs, "drives": drives}


def count(pr):
    return int(git(["rev-list", "--count", "--first-parent", "HEAD"], cwd=pr.top, ok=(0, 128)).strip() or 0)


class Source:
    """One repository on the map: its history, or its live recording if one is running."""

    def __init__(self, rel, pr, rid=""):
        self.pr, self.rid, self.sig = pr, rid, None
        # Marked, so it cannot collide with files the outer repository once kept at the same path.
        self.prefix = f"{rel} (own repo)/" if rel else ""
        self.rec = self.pick()
        self.shown = self.rec["tip"] if self.rec else pr.head()
        self.changed()

    def pick(self):
        if self.rid:
            rec = self.pr.recording(self.rid)
            if not rec:
                raise GitError(f"no recording {self.rid}")
            return rec
        recs = self.pr.recordings()
        return recs[-1] if recs and recs[-1]["active"] else None

    def changed(self):
        """Has HEAD moved since last asked? Two stats, so it can be asked often."""
        sig = []
        for name in ("HEAD", os.path.join("logs", "HEAD")):
            try:
                sig.append(os.stat(os.path.join(self.pr.git_dir, name)).st_mtime_ns)
            except OSError:
                sig.append(0)
        was, self.sig = self.sig, sig
        return was != sig

    def history(self):
        return events(self.pr, self.shown, self.prefix) if self.shown else iter(())

    def news(self):
        """Events since last time, or None if the past itself was rewritten."""
        rec = self.pick()
        if rec:
            tip = rec["tip"]
        elif self.rec or not self.changed():        # a recording that went idle holds its last frame
            return []
        else:
            tip = self.pr.head()
        self.rec = rec or self.rec
        if tip == self.shown:
            return []
        span = f"{self.shown}..{tip}" if self.shown else tip
        if self.shown:
            chain = git(["rev-list", "--first-parent", "--parents", span], cwd=self.pr.top, env=self.pr.read_env()).decode().split("\n")
            if not chain[0] or chain[-2].split()[1:2] != [self.shown]:
                return None
        self.shown = tip
        return list(events(self.pr, span, self.prefix))


def follow(sources):
    """Yield events, then None whenever idle, forever."""
    yield from heapq.merge(*(s.history() for s in sources), key=lambda e: e["t"])
    yield {"ready": True, "live": any(s.rec and time.time() - s.rec["updated"] < 900 for s in sources)}
    while True:
        yield None
        fresh = []
        for s in sources:
            new = s.news()
            if new is None:
                yield {"reset": True}
                return
            fresh += new
        if fresh:
            yield from sorted(fresh, key=lambda e: e["t"])
            yield {"ready": True}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        port = self.server.server_address[1]
        # Other web pages must not be able to read local folders through this port.
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}") or \
                self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin"):
            return self.send_error(403)
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
        try:
            if url.path in STATIC:
                name, kind = STATIC[url.path]
                with open(os.path.join(HERE, "web", name), "rb") as f:
                    self.reply(200, f.read(), kind + "; charset=utf-8")
            elif url.path == "/api/browse":
                self.json(200, browse(q.get("dir", "")))
            elif url.path == "/api/project":
                path = q.get("path", "")
                repos = [{"rel": rel, "name": pr.name, "changes": count(pr), "recordings": pr.recordings()}
                         for rel, pr in discover(path)]
                self.json(200, {"path": path, "name": os.path.basename(path.rstrip("/\\")) or path, "repos": repos})
            elif url.path == "/api/events":
                want = q.get("repos", "").split("|")
                self.stream([Source(rel, pr, q.get("rec", "")) for rel, pr in discover(q.get("path", "")) if rel in want])
            else:
                self.send_error(404)
        except (GitError, OSError) as e:
            if not isinstance(e, ConnectionError):
                self.json(400, {"error": str(e)})

    def stream(self, sources):
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            for ev in follow(sources):
                if ev is None:
                    self.wfile.write(b"\n")         # also how a closed browser tab is noticed
                    self.wfile.flush()
                    time.sleep(.25)
                else:
                    self.wfile.write(json.dumps(ev, separators=(",", ":"), ensure_ascii=False).encode() + b"\n")
        except ConnectionError:
            pass
        except GitError as e:
            self.wfile.write(json.dumps({"error": str(e)}).encode() + b"\n")

    def json(self, code, obj):
        self.reply(code, json.dumps(obj).encode(), "application/json")

    def reply(self, code, body, kind):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"           # on Windows it would let two servers share the port


def main():
    global START
    ap = argparse.ArgumentParser(description="Replay a git project's history as a map.")
    ap.add_argument("project", nargs="?", default="")
    ap.add_argument("--port", type=int, default=1705)
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    url = f"http://127.0.0.1:{a.port}/"
    if a.project:
        try:
            discover(a.project)
            START = os.path.abspath(a.project).replace("\\", "/")
        except GitError as e:
            sys.exit(str(e))
        url += "#" + quote(START)
    try:
        srv = Server(("127.0.0.1", a.port), Handler)
    except OSError as e:
        sys.exit(f"Port {a.port} is not available ({e.strerror}). Already running? Open {url} or pass --port.")
    print(f"Cartography on-line: {url}\nCtrl-C to stop.", flush=True)
    if not a.no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

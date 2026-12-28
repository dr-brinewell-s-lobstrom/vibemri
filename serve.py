"""Cartography's local web server. Listens on 127.0.0.1 only; reads, never writes.

    serve.py [project] [--port 1705] [--no-open]

GET /api/browse?dir=     folders under dir, for the folder picker
GET /api/project?path=   name, head and recordings of a git project
GET /api/events?path=&rec=
    One JSON object per line. History first, then {"ready": true}, then new
    events as they happen for as long as the browser stays connected.
    {"reset": true} means history was rewritten under us: discard and start over.
"""
import argparse
import json
import os
import string
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from gitcore import HERE, GitError, Project, events, git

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


def follow(pr, rid):
    """Yield events, then None whenever idle, forever. rid '' follows whatever is current."""
    def pick():
        if rid:
            rec = pr.recording(rid)
            if not rec:
                raise GitError(f"no recording {rid}")
            return rec
        recs = pr.recordings()
        return recs[-1] if recs and recs[-1]["active"] else None

    rec = pick()
    shown = rec["tip"] if rec else pr.head()
    rec_id = rec and rec["id"]
    if shown:
        yield from events(pr, shown)
    yield {"ready": True, "rec": rec_id}
    tick = 0
    while True:
        yield None
        tick += 1
        now = pick()
        if now:
            tip = now["tip"]
        elif rec_id:                        # the recording went idle; hold the last frame
            continue
        elif tick % 8:                      # no recording: watch ordinary commits, about every 2 s
            continue
        else:
            tip = pr.head()
        if tip == shown:
            rec_id = now and now["id"]
            continue
        chain = git(["rev-list", "--first-parent", f"{shown}..{tip}"] if shown else ["rev-list", "--first-parent", tip],
                    cwd=pr.top, env=pr.read_env()).split()
        if shown:
            parent = git(["rev-list", "--first-parent", "--parents", "-n1", chain[-1].decode()], cwd=pr.top,
                         env=pr.read_env()).decode().split()[1:2] if chain else []
            if parent != [shown]:
                yield {"reset": True}
                return
        yield from events(pr, f"{shown}..{tip}" if shown else tip)
        shown, rec_id = tip, now and now["id"]
        yield {"ready": True, "rec": rec_id}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        port = self.server.server_address[1]
        # Other web pages must not be able to read local folders through this port.
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}") or \
                self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin"):
            return self.send_error(403)
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path in STATIC:
                name, kind = STATIC[url.path]
                with open(os.path.join(HERE, "web", name), "rb") as f:
                    self.reply(200, f.read(), kind + "; charset=utf-8")
            elif url.path == "/api/browse":
                self.json(200, browse(q.get("dir", "")))
            elif url.path == "/api/project":
                pr = Project(q.get("path", ""))
                self.json(200, {"path": pr.top, "name": pr.name, "head": pr.head(), "recordings": pr.recordings()})
            elif url.path == "/api/events":
                self.stream(Project(q.get("path", "")), q.get("rec", ""))
            else:
                self.send_error(404)
        except (GitError, OSError) as e:
            if not isinstance(e, ConnectionError):
                self.json(400, {"error": str(e)})

    def stream(self, pr, rid):
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            for ev in follow(pr, rid):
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
            START = Project(a.project).top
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

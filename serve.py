"""VibeMRI's local web server. Listens on 127.0.0.1 only; never writes to a project or runs its files.
Videos go to renders/.

    serve.py [project] [--port 2001] [--no-open] [--share]

POST /api/reveal         {path, file}: show a file in the file manager; from VibeMRI's own page only
POST /api/render/...      start, frames, finish, cancel: turn drawn frames into an MP4 with ffmpeg
GET /api/browse?dir=     folders under dir, for the folder picker
GET /api/project?path=   the repositories in and under a folder
GET /api/events?path=&repos=a|b&mode=private|share
    One JSON object per line: prompts, reads and changes. History first, then {"ready": true}, then new
    events as they happen for as long as the browser stays connected.
    {"reset": true} means history was rewritten under us: discard and start over.
"""
import argparse
import heapq
import json
import os
import re
import shutil
import string
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from gitcore import HERE, GitError, discover, events, git
from redact import blanker, scrub
from sessions import Context

STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/map.js": ("map.js", "text/javascript"), "/film.js": ("film.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
          "/logo.jpg": ("logo.jpg", "image/jpeg"), "/mark.png": ("mark.png", "image/png")}
START, LOCKED = "", False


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
    """One repository on the map: its commits, with every recording spliced in where it happened.

    While a recording ran it is the finer account, so commits made during it are not
    replayed; the first commit after it appears as whatever changed since its last frame.
    """

    def __init__(self, rel, pr):
        self.pr = pr
        # Marked, so it cannot collide with files the outer repository once kept at the same path.
        self.prefix = f"{rel} (own repo)/" if rel else ""
        self.sig = self.shown = None
        self.rel, self.pushed = rel, set()
        self.main, self.tips = -1, {}               # position in self.chain; how far into each recording
        self.read_chain()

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

    def read_chain(self):
        """[(sha, time)] along the main line. False if what was already shown is no longer in it."""
        self.changed()
        old = self.chain[self.main] if self.main >= 0 else None
        out = git(["log", "--first-parent", "--reverse", "--format=%H %ct", "HEAD", "--"], cwd=self.pr.top, ok=(0, 128)).decode()
        self.chain = [(r.split()[0], int(r.split()[1])) for r in out.splitlines()]
        self.where = {sha: i for i, (sha, _) in enumerate(self.chain)}
        return old is None or (self.main < len(self.chain) and self.chain[self.main] == old)

    def times(self):
        return [t for _, t in self.chain]

    def run(self, start, tip):
        """Events from `start` (exclusive) to `tip`, joined on to whatever is on screen."""
        join = self.shown if self.shown != start else None
        self.shown = tip
        return events(self.pr, f"{start}..{tip}" if start else tip, self.prefix, join)

    def commits(self, last):
        if last > self.main:
            start = self.chain[self.main][0] if self.main >= 0 else None
            self.main = last
            yield from self.run(start, self.chain[last][0])

    def pending(self):
        for rec in self.pr.recordings():
            if not rec["events"] or self.tips.get(rec["id"]) == rec["tip"]:
                continue
            if rec["id"] not in self.tips:
                at = self.where.get(rec["base"], -1)
                if rec["base"] and at < 0:
                    continue                        # recorded on history that has since been rewritten
                yield from self.commits(at)
            start, self.tips[rec["id"]] = self.tips.get(rec["id"], rec["base"]), rec["tip"]
            yield from self.run(start or None, rec["tip"])
            while self.main + 1 < len(self.chain) and self.chain[self.main + 1][1] <= rec["updated"]:
                self.main += 1
        yield from self.commits(len(self.chain) - 1)

    def pushes(self):
        """New pushes, as events. The link goes to the commit that was pushed."""
        for p in self.pr.pushes(self.pushed):
            t, remote, branch, old, new = p
            link, label = self.pr.web_address(remote)
            a, b = self.where.get(old, -1), self.where.get(new)
            yield {"k": "push", "t": t, "c": t, "repo": self.rel, "at": self.prefix.rstrip("/"), "branch": branch, "home": link, "label": label,
                   # A push whose commit has since been rewritten away may have no page left: link to the repository.
                   "link": f"{link}/commit/{new}" if b is not None and link and link.startswith("https://github.com/") else link,
                   "commits": b - a if b is not None and (a >= 0 or not old.strip("0")) else None, "first": not self.pushed, "ch": []}
            self.pushed.add(p)

    def news(self):
        """Events since last time, or None if the past itself was rewritten."""
        if self.changed() and not self.read_chain():
            return None
        return list(self.pending()) + list(self.pushes())


def follow(folder, sources):
    """Yield events, then None whenever idle, forever."""
    ctx = Context(folder, sources)
    yield from heapq.merge(ctx.events, *(s.pushes() for s in sources), *((ctx.link(e) for e in s.pending()) for s in sources), key=lambda e: e["c"])
    recent = [r["updated"] for s in sources for r in s.pr.recordings() if r["events"]]
    yield {"ready": True, "live": bool(recent) and time.time() - max(recent) < 900}
    while True:
        yield None
        fresh = ctx.news()
        for s in sources:
            new = s.news()
            if new is None:
                yield {"reset": True}
                return
            fresh += [e if e.get("k") == "push" else ctx.link(e) for e in new]
        if fresh:
            fresh += ctx.release(fresh)
            yield from sorted(fresh, key=lambda e: (e["c"], e.get("k") != "prompt"))
            yield {"ready": True}


def reveal(folder, shown):
    """Open the file manager on the folder holding a file, with the file selected. The file itself is never opened."""
    for rel, pr in sorted(discover(folder), key=lambda r: -len(r[0])):
        prefix = f"{rel} (own repo)/" if rel else ""
        if not shown.startswith(prefix):
            continue
        top, full = os.path.normpath(pr.top), os.path.normpath(os.path.join(pr.top, shown[len(prefix):]))
        if not os.path.normcase(full).startswith(os.path.normcase(top) + os.sep) or '"' in full:
            raise GitError("That path is outside the project.")
        if not os.path.lexists(full):
            raise GitError("Not on disk now: it has since been moved or deleted.")
        return show(full)
    raise GitError("That file is not in this project.")


def show(full):
    if os.name == "nt":                             # explorer reads its own command line, so the quotes go exactly here
        import winfront
        before = winfront.explorers()
        subprocess.Popen(f'explorer.exe /select,"{full}"')
        threading.Thread(target=winfront.bring, args=(before,), daemon=True).start()
    else:
        try:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", os.path.dirname(full)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass                                    # no desktop: the page still says where the file is


class Film:
    """One video being made: the page draws the frames, ffmpeg turns them into an MP4 in renders/."""
    now, made, lock = None, None, threading.Lock()          # made: the last one finished

    def __init__(self, name, tag, key):
        folder = os.path.join(HERE, "renders")
        os.makedirs(folder, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{name}-{tag}").strip("-.")[:80] or "video"
        self.id, self.key, self.got, self.done = time.strftime("%Y%m%d-%H%M%S"), key, -1, None
        self.file, self.last, self.frames = f"{safe}-{self.id}.mp4", time.time(), threading.Lock()
        self.final, self.part = os.path.join(folder, self.file), os.path.join(folder, f"{self.id}-{os.getpid()}.unfinished.mp4")       # two servers may start one in the same second
        self.log = open(self.part + ".log", "w+b")
        self.ff = subprocess.Popen(
            [shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", "60", "-i", "-",
             "-vf", "scale=in_range=pc:in_color_matrix=bt601:out_range=tv:out_color_matrix=bt709", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
             "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart", self.part],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self.log,
            creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self.watch, daemon=True).start()

    def watch(self):
        while Film.now is self:
            time.sleep(5)
            if Film.now is self and time.time() - self.last > 120:      # the page was closed or crashed
                self.drop()

    def add(self, data, n):
        with self.frames:
            if n <= self.got:                       # sent again because the answer was lost
                return
            self.last = time.time()
            try:
                self.ff.stdin.write(data)
            except OSError:
                raise GitError(self.why())
            self.got, self.last = n, time.time()

    def why(self):
        self.ff.wait(10)
        self.log.seek(0)
        return "ffmpeg stopped. " + self.log.read().decode("utf-8", "replace").strip()[-300:]

    def finish(self):
        with self.frames:
            if self.done:
                return self.done
            self.last = time.time() + 1800
            self.ff.stdin.close()
            if self.ff.wait(1800):
                raise GitError(self.why())
            os.replace(self.part, self.final)
            self.done, Film.made = {"file": self.file, "mb": round(os.path.getsize(self.final) / 1048576, 1)}, self
            self.drop()
        if not LOCKED:
            show(self.final)
        return self.done

    def drop(self):
        Film.now = None
        if self.ff.poll() is None:
            self.ff.kill()
            self.ff.wait()
        self.log.close()
        for p in (self.part, self.part + ".log"):
            if os.path.exists(p):
                os.remove(p)


def render(what, rid, n, body):
    # The page repeats a request whose answer never came, so each of these can safely arrive twice.
    if what == "start":
        q = json.loads(body)
        if not shutil.which("ffmpeg"):
            raise GitError("ffmpeg was not found.")
        with Film.lock:
            if Film.now and Film.now.key == q["key"]:
                return {"id": Film.now.id}
            if Film.now:
                raise GitError("Another video is being rendered.")
            Film.now = Film(str(q["name"]), str(q["tag"]), q["key"])
            return {"id": Film.now.id}
    film = Film.now
    if what == "finish" and Film.made and Film.made.id == rid:
        return Film.made.done
    if not film or film.id != rid:
        raise GitError("That video is no longer being rendered.")
    if what == "frames":
        film.add(body, n)
    elif what == "finish":
        return film.finish()
    elif what == "cancel":
        film.drop()
    return {}


class Share:
    """Makes events fit for other people's eyes. What was pushed is public already; everything
    else keeps its shape (where, when, how much) and loses its words."""

    def __init__(self, sources):
        self.sources, self.names = sources, {}
        self.read_pushes()

    def read_pushes(self):
        self.public = set()
        for s in self.sources:
            last = max((s.where.get(p[4], -1) for p in s.pr.pushes()), default=-1)
            self.public |= {sha for sha, _ in s.chain[:last + 1]}

    def __call__(self, ev):
        k, who = ev.get("k"), ev.get("who")
        if k == "prompt":
            return dict(ev, text=None)
        if k == "push":
            self.read_pushes()                      # it may be happening now
        if "who" not in ev:
            return ev
        ev = dict(ev, by=None)
        out = not k and not ev["live"] and ev["id"] in self.public
        if not out and not re.fullmatch(r"Claude( \w+ [\d.]+)?|Outside Claude|Before recording", who):
            kind = "Subagent" if k or ev["live"] else "Author"
            ev["who"] = self.names.setdefault(who, f"{kind} {sum(n.startswith(kind) for n in self.names.values()) + 1}")
        if not k:
            if ev["live"]:
                ev["msg"] = "Shell command" if ev["msg"].startswith(("Bash", "PowerShell")) else scrub(ev["msg"])
            else:
                ev["msg"] = scrub(ev["msg"]) if out else "Unpublished change"
        return ev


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
                    self.reply(200, f.read(), kind + ("; charset=utf-8" if kind.startswith("text") else ""))
            elif url.path == "/api/browse":
                self.json(200, browse(q.get("dir", "")))
            elif url.path == "/api/project":
                path = q.get("path", "")
                repos = [{"rel": rel, "name": pr.name, "changes": count(pr), "published": bool(pr.pushes()),
                          "sample": os.path.exists(os.path.join(pr.git_dir, "vibemri-sample"))}
                         for rel, pr in discover(path)]
                self.json(200, {"path": path, "name": os.path.basename(path.rstrip("/\\")) or path, "repos": repos, "locked": LOCKED})
            elif url.path == "/api/render":
                self.json(200, {"ffmpeg": bool(shutil.which("ffmpeg"))})
            elif url.path == "/api/events":
                want = q.get("repos", "").split("|")
                folder = q.get("path", "")
                self.stream(folder, [Source(rel, pr) for rel, pr in discover(folder) if rel in want], LOCKED or q.get("mode") == "share")
            else:
                self.send_error(404)
        except (GitError, OSError) as e:
            if not isinstance(e, ConnectionError):
                self.json(400, {"error": str(e)})

    def do_POST(self):
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}") or \
                self.headers.get("Sec-Fetch-Site") != "same-origin" or (self.path == "/api/reveal" and LOCKED):
            return self.send_error(403)
        try:
            size, url = int(self.headers.get("Content-Length") or 0), urlsplit(self.path)
            if size > (200_000_000 if url.path == "/api/render/frames" else 100_000):
                return self.send_error(413)
            body = self.rfile.read(size)
            q = parse_qs(url.query)
            if url.path in ("/api/render/start", "/api/render/frames", "/api/render/finish", "/api/render/cancel"):
                return self.json(200, render(url.path.rsplit("/", 1)[1], q.get("id", [""])[0], int(q.get("n", ["0"])[0]), body))
            if url.path != "/api/reveal":
                return self.send_error(404)
            q = json.loads(body)
            reveal(str(q["path"]), str(q["file"]))
            self.json(200, {})
        except (GitError, OSError) as e:
            self.json(400, {"error": str(e)})
        except (ValueError, KeyError, TypeError):
            self.send_error(400)

    def stream(self, folder, sources, share):
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        fit, blank = Share(sources) if share else lambda ev: ev, blanker()
        try:
            for ev in follow(folder, sources):
                if ev is None:
                    self.wfile.write(b"\n")         # also how a closed browser tab is noticed
                    self.wfile.flush()
                    time.sleep(.25)
                else:
                    ev = fit(ev)
                    if ev.get("msg"):
                        ev["msg"] = scrub(ev["msg"], places=False)
                    ev = dict(ev, **{k: blank(ev[k]) for k in ("text", "msg", "who", "by") if ev.get(k)})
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
    request_queue_size = 128                        # at the default of 5, Windows refuses connections when busy
    allow_reuse_address = os.name != "nt"           # on Windows it would let two servers share the port


def main():
    global START, LOCKED
    ap = argparse.ArgumentParser(description="Replay a git project's history as a map.")
    ap.add_argument("project", nargs="?", default="")
    ap.add_argument("--port", type=int, default=2001)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--share", action="store_true", help="Share mode only; the page cannot switch to Private")
    a = ap.parse_args()
    LOCKED = a.share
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
    print(f"VibeMRI on-line: {url}\nCtrl-C to stop.", flush=True)
    if not a.no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

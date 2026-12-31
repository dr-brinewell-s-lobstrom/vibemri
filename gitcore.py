"""Shared by serve.py and record.py: locating repositories, reading history as
replayable events, and the recording store. Standard library only.

A recording is a chain of commits in a PRIVATE object store under recordings/.
Its first commit's parent is the project's own HEAD at the time, so `git log` on
the recording walks the live edits and then the project's whole history. The
project's repository is read, never written: no refs, objects or index entries.
"""
import hashlib
import json
import os
import re
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
STORE = os.environ.get("VIBEMRI_STORE") or os.path.join(HERE, "recordings")
IDLE_S = 4 * 3600               # a recording idle this long is closed; the next edit starts another
LIVE_MAIL = "live@codemri.invalid"      # the old name, on purpose: it is how recordings already made are recognised
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class GitError(Exception):
    pass


def clean_env(extra=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env.update(extra or {})
    return env


def git(args, cwd=None, env=None, data=None, ok=(0,)):
    p = subprocess.run(["git", *args], cwd=cwd, env=env or clean_env(), input=data,
                       stdin=subprocess.DEVNULL if data is None else None,
                       capture_output=True, creationflags=NO_WINDOW)
    if p.returncode not in ok:
        raise GitError(f"git {args[0]}: {p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout


class Project:
    """A git work tree, plus where its recordings live."""

    def __init__(self, folder, known=None):
        if known:                                           # as saved by facts(): saves asking git
            self.top, self.git_dir, self.objects, self.index = known
            self.prefix = ""
            self.locate()
            return
        try:
            out = git(["rev-parse", "--path-format=absolute", "--show-toplevel", "--absolute-git-dir",
                       "--git-path", "objects", "--git-path", "index", "--show-prefix"], cwd=folder)
        except (OSError, GitError) as e:
            raise GitError(f"not a git project: {folder}") from e
        rows = out.decode("utf-8").split("\n")
        self.top, self.git_dir, self.objects, self.index, self.prefix = rows[:5]
        self.locate()

    def facts(self):
        return [self.top, self.git_dir, self.objects, self.index]

    def locate(self):
        self.name = os.path.basename(self.top) or self.top
        key = hashlib.sha1(os.path.normcase(os.path.normpath(self.top)).encode()).hexdigest()[:10]
        self.store = os.path.join(STORE, f"{re.sub(r'[^A-Za-z0-9._-]+', '-', self.name)}-{key}")

    def env(self):
        """Environment in which git reads the project but writes only to the store."""
        return clean_env({
            "GIT_DIR": self.git_dir, "GIT_WORK_TREE": self.top,
            "GIT_INDEX_FILE": os.path.join(self.store, "index"),
            "GIT_OBJECT_DIRECTORY": os.path.join(self.store, "objects"),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": self.objects,
        })

    def read_env(self):
        return self.env() if os.path.isdir(os.path.join(self.store, "objects")) else clean_env({"GIT_DIR": self.git_dir})

    def head(self):
        return git(["rev-parse", "-q", "--verify", "HEAD^{commit}"], cwd=self.top, ok=(0, 1, 128)).decode().strip()

    def pushes(self, skip=()):
        """Every push made from this machine, from git's own log of them: [(time, remote, branch, old, new)].
        Purely local; the remote is never contacted. git forgets entries after about 90 days unless told otherwise."""
        root, out = os.path.join(os.path.dirname(self.objects), "logs", "refs", "remotes"), []
        for base, _, names in os.walk(root):
            for n in names:
                remote, _, branch = os.path.relpath(os.path.join(base, n), root).replace("\\", "/").partition("/")
                with open(os.path.join(base, n), encoding="utf-8", errors="replace") as f:
                    for row in f:
                        who, _, why = row.rstrip("\n").partition("\t")
                        if why.startswith("update by push"):
                            w = who.split()
                            out.append((int(w[-2]), remote, branch, w[0], w[1]))
        return sorted(p for p in out if p not in skip)

    def web_address(self, remote):
        """(link or None, label) for a remote, with any user name or token taken out."""
        url = git(["remote", "get-url", remote], cwd=self.top, ok=(0, 2, 128)).decode("utf-8", "replace").strip()
        m = re.match(r"(?:https?://|ssh://)(?:[^/@]*@)?([^/:]+)(?::\d+)?/(.+?)(?:\.git)?/?$", url) or \
            re.match(r"(?:[\w.-]+@)?([\w.-]+\.\w+):(?!/)(.+?)(?:\.git)?/?$", url)
        return (f"https://{m[1]}/{m[2]}", f"{m[1]}/{m[2]}") if m else (None, remote)

    # -- recordings: <store>/<id>.log holds one "commit tree" line per event, after a JSON header line

    def recordings(self):
        try:
            names = sorted(n for n in os.listdir(self.store) if n.endswith(".log"))
        except FileNotFoundError:
            return []
        out = []
        for n in names:
            r = self.recording(n[:-4])
            if r:
                out.append(r)
        return out

    def recording(self, rid):
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}", rid or ""):
            return None
        path = os.path.join(self.store, rid + ".log")
        try:
            with open(path, "rb") as f:
                body = f.read()
            updated = os.path.getmtime(path)
        except FileNotFoundError:
            return None
        rows = body[:body.rfind(b"\n") + 1].decode().splitlines()       # ignore a half-written last line
        if not rows:
            return None
        head = json.loads(rows[0])
        last = rows[-1].split() if len(rows) > 1 else [head["base"], head["base_tree"]]
        return {"id": rid, "base": head["base"], "started": head["started"], "updated": updated,
                "tip": last[0], "tree": last[1], "events": len(rows) - 1,
                "active": time.time() - updated < IDLE_S}


def discover(folder, depth=4, budget=4.0):
    """Every repository to draw for a folder: its own, if it has one, and those nested
    inside it, which its own history knows nothing about. [(path relative to folder, Project)]"""
    folder, found, end = os.path.abspath(folder), [], time.time() + budget
    if not os.path.isdir(folder):
        raise GitError(f"no such folder: {folder}")
    try:
        found.append(("", Project(folder)))
    except GitError:
        pass
    level = [folder]
    for _ in range(depth):
        below = []
        for d in level:
            try:
                kids = [e for e in os.scandir(d) if e.is_dir(follow_symlinks=False)]
            except OSError:
                continue
            for e in kids:
                if e.name.startswith(".") or e.name == "node_modules" or time.time() > end:
                    continue
                if os.path.exists(os.path.join(e.path, ".git")):    # and not into it: its own nested repos are its business
                    try:
                        found.append((os.path.relpath(e.path, folder).replace("\\", "/"), Project(e.path)))
                    except GitError:
                        pass
                else:
                    below.append(e.path)
        level = below
    if not found:
        raise GitError(f"no git project in or under {folder}")
    return found


# ---------------------------------------------------------------- history -> events

OFF = 35                        # profile characters run '#'..'[', which JSON never has to escape
CAP = 56


def profile(line):
    """One source line as two characters: where its ink starts and ends, in half-columns."""
    s = line.rstrip()
    if not s:
        return "##"
    s = s.expandtabs(4)
    ind = len(s) - len(s.lstrip())
    return chr(OFF + min(CAP - 1, ind // 2)) + chr(OFF + min(CAP, (len(s) + 1) // 2))


def unquote(p):
    """Undo git's C-style quoting of unusual paths."""
    if not p.startswith(b'"'):
        return p.decode("utf-8", "replace")
    esc = {b"n": b"\n", b"t": b"\t", b"r": b"\r", b"a": b"\a", b"b": b"\b", b"f": b"\f", b"v": b"\v"}
    out = re.sub(rb'\\([0-7]{3}|.)', lambda m: bytes([int(m[1], 8)]) if len(m[1]) == 3 else esc.get(m[1], m[1]), p[1:-1])
    return out.decode("utf-8", "replace")


def same_path(rest):
    """The path from 'a/X b/X', the only place an empty or binary file's name appears."""
    if rest.startswith(b'"'):
        return unquote(rest[:len(rest) // 2])[2:]
    return rest[2:(len(rest) - 1) // 2].decode("utf-8", "replace")


HUNK = re.compile(rb"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

DIFF = ["-p", "-U0", "-M", "--inter-hunk-context=0", "--no-color", "--no-ext-diff", "--no-textconv", "--submodule=short",
        "--src-prefix=a/", "--dst-prefix=b/"]
CONF = ["-c", "core.quotepath=off", "-c", "log.showSignature=false", "-c", "log.showRoot=true"]
HEAD = "--format=%x01%H%x1f%an%x1f%ae%x1f%ct%x1f%(trailers:key=Co-Authored-By,valueonly,separator=%x1e)%x1f%(trailers:key=Session,valueonly,separator=%x1e)%x1f%s"
LOG = ["log", "--reverse", "--first-parent", "--diff-merges=first-parent", "--no-notes", "--encoding=UTF-8", HEAD]


def header(row):
    """A commit as an event. `who` is whoever wrote the change: Claude, by model, when the commit says so; `by` signed it."""
    sha, by, mail, t, helpers, sid, msg = row.decode("utf-8", "replace").split("\x1f", 6)
    live = mail == LIVE_MAIL
    ai = [h.split("<")[0].strip() for h in helpers.split("\x1e") if "claude" in h.lower()]
    return {"id": sha, "who": by if live or not ai else ai[0], "by": None if live else by, "t": int(t), "c": int(t),
            "msg": msg, "live": live, "sid": sid, "ch": []}


def events(project, span, prefix="", first_from=None):
    """Yield one event per commit in `span` (a revision or a..b), oldest first.

    {id, who, by, t, msg, live, ch: [{p, op: A|M|D|R, from?, bin?, h: [[new_start, removed, added], ...]}]}
    `prefix` goes in front of every path, to place a nested repository on a larger map.
    `first_from` is the state on screen when it is not the first commit's parent: that
    commit is then shown as the difference from there.
    Hunks carry both sides as line profiles, so each event can be applied and undone exactly.
    """
    skip = None
    if first_from:
        top = git([*CONF, "log", "--first-parent", "--no-notes", "--encoding=UTF-8", "--no-patch", HEAD.replace("%x01", ""), span, "--"],
                  cwd=project.top, env=project.read_env()).rstrip(b"\n").split(b"\n")
        if not top[-1]:
            return
        ev = header(top[-1])
        skip = ev["id"]
        yield from parse(project, ["diff", *DIFF, first_from, skip, "--"], prefix, ev)
    for ev in parse(project, [*LOG, *DIFF, span, "--"], prefix):
        if ev["id"] != skip:
            yield ev


def parse(project, args, prefix, ev=None):
    p = subprocess.Popen(["git", *CONF, *args], cwd=project.top, env=project.read_env(),
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         creationflags=NO_WINDOW, bufsize=1 << 20)
    ch = None

    def placed(ev):
        if prefix:
            for c in ev["ch"]:
                c["p"] = prefix + c["p"]
                if "from" in c:
                    c["from"] = prefix + c["from"]
        return ev
    try:
        src = p.stdout
        line = src.readline()
        while line:
            row = line.rstrip(b"\n")
            if row[:1] == b"\x01":
                if ev:
                    yield placed(ev)
                ev = header(row[1:])
                ch = None
            elif row.startswith(b"diff --git "):
                ch = {"p": same_path(row[11:]), "op": "M", "h": []}
                ev["ch"].append(ch)
            elif ch is not None:
                m = HUNK.match(row)
                if m:
                    minus = int(m[2]) if m[2] else 1
                    plus = int(m[4]) if m[4] else 1
                    gone, came = [], []
                    while minus or plus:
                        body = src.readline()
                        if not body:
                            break
                        if body[:1] == b"-":
                            gone.append(profile(body[1:].decode("utf-8", "replace"))); minus -= 1
                        elif body[:1] == b"+":
                            came.append(profile(body[1:].decode("utf-8", "replace"))); plus -= 1
                    start = int(m[3]) - (1 if came else 0)              # zero-based index in the new file
                    ch["h"].append([start, "".join(gone), "".join(came)])
                elif row.startswith(b"new file"):
                    ch["op"] = "A"
                elif row.startswith(b"deleted file"):
                    ch["op"] = "D"
                elif row.startswith(b"rename from "):
                    ch["op"], ch["from"] = "R", unquote(row[12:])
                elif row.startswith(b"rename to "):
                    ch["p"] = unquote(row[10:])
                elif row.startswith(b"Binary files "):
                    ch["bin"] = 1
            line = src.readline()
        if ev:
            yield placed(ev)
        err = p.stderr.read().decode("utf-8", "replace").strip()
        if p.wait():
            raise GitError(err)
    finally:
        if p.poll() is None:
            p.kill()
        p.stdout.close()
        p.stderr.close()
        p.wait()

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
STORE = os.environ.get("CARTOGRAPHY_STORE") or os.path.join(HERE, "recordings")
IDLE_S = 4 * 3600               # a recording idle this long is closed; the next edit starts another
LIVE_MAIL = "live@cartography.invalid"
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

    def __init__(self, folder):
        try:
            out = git(["rev-parse", "--path-format=absolute", "--show-toplevel", "--absolute-git-dir",
                       "--git-path", "objects", "--git-path", "index", "--show-prefix"], cwd=folder)
        except (OSError, GitError) as e:
            raise GitError(f"not a git project: {folder}") from e
        rows = out.decode("utf-8").split("\n")
        self.top, self.git_dir, self.objects, self.index, self.prefix = rows[:5]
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

LOG = ["-c", "core.quotepath=off", "-c", "log.showSignature=false", "-c", "log.showRoot=true", "-c", "diff.orderFile=",
       "log", "--reverse", "--first-parent", "--diff-merges=first-parent", "-p", "-U0", "-M", "--inter-hunk-context=0",
       "--no-color", "--no-ext-diff", "--no-textconv", "--submodule=short", "--no-notes", "--encoding=UTF-8",
       "--src-prefix=a/", "--dst-prefix=b/", "--format=%x01%H%x1f%P%x1f%an%x1f%ae%x1f%at%x1f%s"]


def events(project, span):
    """Yield one event per commit in `span` (a revision or a..b), oldest first.

    {id, who, t, msg, live, merge, ch: [{p, op: A|M|D|R, from?, bin?, h: [[new_start, removed, added], ...]}]}
    Hunks carry both sides as line profiles, so each event can be applied and undone exactly.
    """
    p = subprocess.Popen(["git", *LOG, span, "--"], cwd=project.top, env=project.read_env(),
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         creationflags=NO_WINDOW, bufsize=1 << 20)
    ev = ch = None
    try:
        src = p.stdout
        line = src.readline()
        while line:
            row = line.rstrip(b"\n")
            if row[:1] == b"\x01":
                if ev:
                    yield ev
                sha, parents, who, mail, t, msg = row[1:].decode("utf-8", "replace").split("\x1f", 5)
                ev = {"id": sha, "who": who, "t": int(t), "msg": msg, "live": mail == LIVE_MAIL,
                      "merge": len(parents.split()) > 1, "ch": []}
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
            yield ev
        err = p.stderr.read().decode("utf-8", "replace").strip()
        if p.wait():
            raise GitError(err)
    finally:
        if p.poll() is None:
            p.kill()
        p.stdout.close()
        p.stderr.close()
        p.wait()

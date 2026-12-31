"""What Claude Code's own session files know about a folder: the prompts, and what was
read and edited because of them. Read-only, and only ever read on this machine.

Session files get pruned, so each one's digest is kept in recordings/sessions/ and
still used after the original is gone. A digest holds prompts, times and file paths,
with keys, tokens and passwords removed (redact.py) before anything is written.
"""
import hashlib
import json
import os
import re
from datetime import datetime

from gitcore import STORE
from redact import scrub, secret_file

PROJECTS = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude"), "projects")
VERSION = 4
EDITS = {"Edit": "file_path", "MultiEdit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
LOOKS = {"cat", "head", "tail", "less", "nl", "sed", "grep", "rg", "awk", "wc", "bat"}


def stamp(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def model_name(m):
    """claude-opus-5-5 -> Claude Opus 5.5"""
    p = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{6,})?(?:\[.*\])?", m or "")
    return f"Claude {p[1].title()} {p[2]}{'.' + p[3] if p[3] else ''}" if p else "Claude"


def native(path, cwd):
    if os.name == "nt":
        path = re.sub(r"^/([a-zA-Z])(?=/|$)", r"\1:", path)
    return os.path.normpath(os.path.join(cwd, path)).replace("\\", "/")


def moves():
    """Project folders that were moved, from recordings/moved.json: {"C:/old/place": "C:/new/place"}. Sessions keep the old path for good."""
    try:
        with open(os.path.join(STORE, "moved.json"), encoding="utf-8") as f:
            return list(json.load(f).items())
    except FileNotFoundError:
        return []


def rebase(path, old, new):
    """`path` with the folder `old` at its start replaced by `new`; None if it is not in there."""
    p = path.replace("\\", "/")
    low, old = os.path.normcase(p).replace("\\", "/"), os.path.normcase(old).replace("\\", "/")
    return new + p[len(old):] if low == old or low.startswith(old + "/") else None


def shell_reads(cmd, cwd):
    """Files a shell command plainly just looks at: `cat a.md`, `sed -n 1,9p b.py`. A guess, kept cautious."""
    out = []
    for part in re.split(r"&&|\|\||[;|\n]", cmd or ""):
        words = [w.strip("\"'") for w in part.split()]
        if words[:1] == ["cd"] and len(words) == 2:
            cwd = native(words[1], cwd)
        if not words or words[0] not in LOOKS or ">" in part or "<<" in part or (words[0] == "sed" and "-n" not in words):
            continue
        out += [native(w, cwd) for w in words[1:] if re.fullmatch(r"[\w./:~ -]*\w\.\w{1,5}", w) and w[0] != "-"]
    return list(dict.fromkeys(out))[:12]


def prompt_text(row):
    """The text if a person typed this row, else None. Commands, notifications and summaries are not prompts."""
    a = row.get("attachment") or {}
    if (row.get("origin") or a.get("origin") or {}).get("kind") != "human":
        return None
    c = a.get("prompt") if a else (row.get("message") or {}).get("content")
    if isinstance(c, list):
        c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
    return typed(c)


def typed(c):
    """What a person wrote, or None: Claude Code also submits notifications and command output as prompts."""
    c = re.sub(r"<(system-reminder|task-notification|local-command-\w+)>.*?</\1>", "", c or "", flags=re.S).strip()
    c = re.sub(r"</?pasted_content[^>]*>", "", c).strip()
    return None if not c or c.startswith(("<command-", "<task-notification")) else c


def digest(path):
    """{prompts: [[uuid, t, cwd, text]], acts: [[tool id, start, end, kind, path, model]]} kind: read, edit, commit"""
    prompts, acts, waiting = [], [], {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"tool_use"' not in line and '"tool_result"' not in line and '"human"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("type") not in ("user", "assistant", "attachment") or "timestamp" not in row:
                continue
            t, cwd = stamp(row["timestamp"]), row.get("cwd") or ""
            text = prompt_text(row)
            if text:
                prompts.append([row.get("uuid"), t, cwd, scrub(text, places=False)[:6000]])
                continue
            msg = row.get("message") or {}
            for x in msg.get("content") if isinstance(msg.get("content"), list) else []:
                if x.get("type") == "tool_result" and x.get("tool_use_id") in waiting:
                    waiting.pop(x["tool_use_id"])[2] = t
                if x.get("type") != "tool_use":
                    continue
                name, given = x["name"], x.get("input") or {}
                who, found = model_name(msg.get("model")), []
                if name in EDITS and given.get(EDITS[name]):
                    found = [("edit", native(given[EDITS[name]], cwd))]
                elif name == "Read" and given.get("file_path"):
                    found = [("read", native(given["file_path"], cwd))]
                elif name in ("Bash", "PowerShell"):
                    cmd = given.get("command") or ""
                    found = [("read", p) for p in shell_reads(cmd, cwd)]
                    if "commit" in cmd:
                        waiting[x["id"]] = act = [x["id"], t, t, "commit", "", who]
                        acts.append(act)
                acts += [[x["id"], t, t, k, p, who] for k, p in found if not secret_file(p)]
    return {"prompts": prompts, "acts": acts}


def agent_label(meta, fallback):
    try:
        with open(meta, encoding="utf-8") as f:
            m = json.load(f)
        return (m.get("description") or m.get("agentType") or fallback)[:44]
    except (OSError, ValueError):
        return fallback


def slug(path):
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(path)).lower()


def sessions(folder):
    """Digests of every session started in, under or above `folder`."""
    d, up = os.path.abspath(folder), set()
    places = [d] + [was for was in (rebase(d, new, old) for old, new in moves()) if was]        # where it is, and where it used to be
    here = [slug(p) for p in places]
    for d in places:
        while os.path.dirname(d) != d:
            d = os.path.dirname(d)
            up.add(slug(d))
    keep = os.path.join(STORE, "sessions")
    os.makedirs(keep, exist_ok=True)
    jobs = {}
    for name in os.listdir(keep):                           # digests, including of files since pruned
        try:
            with open(os.path.join(keep, name), encoding="utf-8") as f:
                old = json.load(f)
            jobs[old["path"]] = old
        except (OSError, ValueError, KeyError):
            pass
    out = []

    def wanted(project):
        p = project.lower()
        return p in up or any(p == h or p.startswith(h + "-") for h in here)
    live = set()
    for project in os.listdir(PROJECTS) if os.path.isdir(PROJECTS) else []:
        if not wanted(project):
            continue
        for base, _, names in os.walk(os.path.join(PROJECTS, project)):
            for n in names:
                if not n.endswith(".jsonl"):
                    continue
                path = os.path.join(base, n)
                sub = os.path.basename(base) == "subagents"
                if not sub and base != os.path.join(PROJECTS, project):
                    continue
                st = os.stat(path)
                live.add(path)
                have = jobs.get(path)
                if not have or [have["size"], have["mtime"], have["version"]] != [st.st_size, st.st_mtime_ns, VERSION]:
                    have = dict(digest(path), path=path, size=st.st_size, mtime=st.st_mtime_ns, version=VERSION, project=project,
                                sid=os.path.basename(os.path.dirname(base)) if sub else n[:-6],
                                agent=agent_label(path[:-6] + ".meta.json", n[6:-6]) if sub else None)
                    with open(os.path.join(keep, hashlib.sha1(path.encode()).hexdigest()[:16] + ".json"), "w", encoding="utf-8", newline="\n") as f:
                        json.dump(have, f)
                out.append(have)
    out += [d for p, d in jobs.items() if p not in live and wanted(d["project"])]
    return out


# ---------------------------------------------------------------- the recorder's own journal

JOURNAL = os.path.join(STORE, "journal.jsonl")


class Context:
    """Prompts, reads and edits for the repositories on a map, and which prompt each commit answers to."""

    def __init__(self, folder, sources):
        self.folder = os.path.normcase(os.path.abspath(folder)).replace("\\", "/")
        self.places = sorted(((os.path.normcase(s.pr.top).replace("\\", "/") + "/", s.prefix) for s in sources), key=lambda p: -len(p[0]))
        self.moves = moves()
        self.turns, self.pos, self.held = {}, 0, {}         # turns: sid -> [[t, id, cwd, text, key]] in time order
        acts, windows = [], []
        journal = self.journal()
        since = {}
        for j in journal:
            since.setdefault(j["sid"], j["t"])
        for j in journal:
            if j["k"] == "prompt":
                self.turn(j["sid"], j["t"], j["cwd"], j["text"])
            else:
                acts.append((j["t"], j["k"], j["path"], j["who"], j["sid"]))
        seen = set()
        for d in sessions(folder):
            for uid, t, cwd, text in d["prompts"]:
                if uid not in seen and not d["agent"]:
                    seen.add(uid)
                    self.turn(d["sid"], t, cwd, text)
            for tid, a, b, kind, path, who in d["acts"]:
                if (tid, kind, path) in seen:               # resumed sessions repeat their past
                    continue
                seen.add((tid, kind, path))
                if kind == "commit":
                    windows.append((a, b, d["sid"]))
                elif a < since.get(d["sid"], 1e18):         # from there on the journal has it
                    acts.append((a, "touch" if kind == "edit" else "read", path, d["agent"] or who, d["sid"]))
        self.windows = sorted(windows)
        self.used, self.events = {}, []
        for t, k, path, who, sid in acts:
            e = self.act(t, k, path, who, sid)
            if e:
                self.events.append(e)
        for s in sources:
            for t in s.times():
                turn = self.by_commit(t)
                if turn:
                    self.used[turn] = self.used.get(turn, 0) + 1
        for sid, turns in self.turns.items():
            self.events += [e for e in (self.prompt(t) for t in turns) if e]
        self.events.sort(key=lambda e: e["c"])

    def now(self, path):
        return next((p for p in (rebase(path, *m) for m in self.moves) if p), path)

    def turn(self, sid, t, cwd, text):
        key = (sid, re.sub(r"\s+", "", text)[:80])
        have = self.turns.setdefault(sid, [])
        if any(h[4] == key and abs(h[0] - t) < 300 for h in have):
            return None
        row = [t, f"{sid[:8]}-{int(t * 1000)}", self.now(cwd), text, key]
        have.append(row)
        have.sort(key=lambda r: r[0])
        return row

    def at(self, sid, t):
        best = None
        for r in self.turns.get(sid, []):
            if r[0] <= t:
                best = r[1]
        return best

    def place(self, path):
        path = self.now(path)
        low = os.path.normcase(path).replace("\\", "/")
        for top, prefix in self.places:
            if low.startswith(top):
                return prefix + path.replace("\\", "/")[len(top):]
        return None

    def act(self, t, k, path, who, sid):
        p = self.place(path)
        if not p:
            return None
        turn = self.at(sid, t)
        self.used[turn] = self.used.get(turn, 0) + 1
        return {"k": k, "t": t, "c": t, "who": who, "p": p, "turn": turn, "ch": []}

    def prompt(self, row):
        """A prompt belongs on the map if it was given inside the folder or led to something in it."""
        t, tid, cwd, text, _ = row
        c = os.path.normcase(cwd).replace("\\", "/")
        n = self.used.get(tid, 0)
        if not n and not (c == self.folder or c.startswith(self.folder + "/")):
            return None
        return {"k": "prompt", "t": t, "c": t, "id": tid, "turn": tid, "text": text, "n": n, "ch": []}

    def by_commit(self, t):
        """The prompt behind an ordinary commit: the one session whose commit command was running at that second."""
        sids = {sid for a, b, sid in self.windows if a - 1 <= t <= b + 1}
        return self.at(sids.pop(), t + 1) if len(sids) == 1 else None

    def link(self, ev):
        sid = ev.pop("sid", "")
        # A commit may name its session outright ("Session: <id>" in the message); otherwise go by the clock.
        turn = self.at(sid, ev["c"] + 1) if sid else None
        ev["turn"] = turn if turn or ev["live"] else self.by_commit(ev["c"])
        if ev["turn"]:                                      # git keeps whole seconds: never sort a change ahead of its own prompt
            ev["c"] = max(ev["c"], int(ev["turn"].rsplit("-", 1)[1]) / 1000 + .001)
        return ev

    # -- live

    def journal(self):
        try:
            with open(JOURNAL, "rb") as f:
                f.seek(self.pos)
                body = f.read()
        except FileNotFoundError:
            return []
        body = body[:body.rfind(b"\n") + 1]
        self.pos += len(body)
        return [json.loads(r) for r in body.decode("utf-8", "replace").splitlines()]

    def news(self):
        out = []
        for j in self.journal():
            if j["k"] == "prompt":
                row = self.turn(j["sid"], j["t"], j["cwd"], j["text"])
                c = os.path.normcase(j["cwd"]).replace("\\", "/")
                if row:
                    e = {"k": "prompt", "t": row[0], "c": row[0], "id": row[1], "turn": row[1], "text": row[3], "n": None, "ch": []}
                    if c == self.folder or c.startswith(self.folder + "/"):
                        out.append(e)
                    else:
                        self.held[row[1]] = e       # given elsewhere: shown if and when it reaches this map
            else:
                e = self.act(j["t"], j["k"], j["path"], j["who"], j["sid"])
                if e:
                    out.append(e)
        return out

    def release(self, fresh):
        out = []
        for e in fresh:
            p = self.held.pop(e.get("turn"), None)
            if p:
                p["c"] = min(x["c"] for x in fresh)
                out.append(p)
        return out

"""Records Claude Code's work as it happens: prompts, files read, files changed.

    record.py hook                 called by Claude Code, with the hook event on stdin
    record.py wire <folder>        add the hooks to <folder>/.claude/settings.local.json
    record.py unwire <folder>      take them out again
    (<folder> is where Claude Code is started; `--user` means ~/.claude/settings.json: everywhere)

The hook must never get in Claude's way: it prints nothing, always exits 0, and
puts its own failures in recordings/errors.log.
"""
import hashlib
import json
import os
import re
import shutil
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from gitcore import LIVE_MAIL, STORE, GitError, Project, discover, git
from redact import carries_secret, scrub, secret_file
from sessions import JOURNAL, agent_label, model_name, native, shell_reads, typed

FILE_TOOLS = {"Edit": "file_path", "MultiEdit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
SHELL_TOOLS = ("Bash", "PowerShell")
MATCHER = "|".join([*FILE_TOOLS, *SHELL_TOOLS, "Read"])
BIG = 5 * 1024 * 1024           # untracked files above this are left out: shell output, datasets, builds
QUIET = ["-c", "core.fsmonitor=false", "-c", "core.splitIndex=false", "-c", "core.untrackedCache=false", "-c", "core.safecrlf=false"]


class Lock:
    """Parallel subagents fire hooks in parallel; the shadow index takes one writer at a time."""

    def __init__(self, path):
        self.path = path

    def __enter__(self):
        end = time.time() + 25
        while True:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL))
                return
            except (FileExistsError, PermissionError):      # PermissionError: Windows, mid-delete
                try:
                    if time.time() - os.path.getmtime(self.path) > 60:
                        os.remove(self.path)                # left behind by a killed hook
                        continue
                except OSError:
                    pass
                if time.time() > end:
                    raise TimeoutError("recording store is locked")
                time.sleep(.03)

    def __exit__(self, *_):
        os.remove(self.path)


def update(pr, env, paths):
    keep = []
    for p in paths:
        full = os.path.join(pr.top, p)
        if p.endswith("/") or secret_file(p):               # an embedded repository; a key by its name
            continue
        try:
            if os.path.getsize(full) > BIG:
                continue
            with open(full, "rb") as f:
                if carries_secret(f.read()):                # a key by its contents: this version is never stored
                    continue
        except OSError:
            pass                                            # deleted: --remove handles it
        keep.append(p)
    if keep:
        git([*QUIET, "update-index", "--add", "--remove", "-z", "--stdin"], cwd=pr.top, env=env,
            data="\0".join(keep).encode() + b"\0")
    return bool(keep)


def changed(pr, env):
    asks = (["diff-files", "--name-only", "-z"], ["ls-files", "-o", "--exclude-standard", "-z"])
    with ThreadPoolExecutor(2) as pool:
        out = b"".join(pool.map(lambda q: git([*QUIET, *q], cwd=pr.top, env=env), asks))
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def ignored(pr, rel):
    try:
        git(["check-ignore", "-q", "--", rel], cwd=pr.top)
        return True
    except GitError:                                        # exit 1: not ignored
        return False


def commit(pr, env, rec, who, msg):
    """Append the shadow index as an event, if it differs from the last one."""
    tree = git([*QUIET, "write-tree"], cwd=pr.top, env=env).decode().strip()
    if tree == rec["tree"]:
        return
    e = dict(env, GIT_AUTHOR_NAME=who, GIT_COMMITTER_NAME=who, GIT_AUTHOR_EMAIL=LIVE_MAIL, GIT_COMMITTER_EMAIL=LIVE_MAIL)
    sha = git(["commit-tree", tree, *(["-p", rec["tip"]] if rec["tip"] else [])], cwd=pr.top, env=e,
              data=scrub(msg, places=False).encode("utf-8", "replace")).decode().strip()
    with open(os.path.join(pr.store, rec["id"] + ".log"), "ab") as f:
        f.write(f"{sha} {tree}\n".encode())
    rec.update(tip=sha, tree=tree)


def begin(pr, env, hold=None):
    """Start a recording. Work already uncommitted becomes its first event, minus
    `hold`: the file whose edit triggered this, which is about to get its own."""
    index = os.path.join(pr.store, "index")
    if not os.path.exists(index) and os.path.exists(pr.index):
        shutil.copyfile(pr.index, index)                    # carries git's stat cache, so no full re-read
    head = pr.head()
    base_tree = git(["rev-parse", head + "^{tree}"], cwd=pr.top).decode().strip() if head else ""
    rid = time.strftime("%Y%m%d-%H%M%S")
    with open(os.path.join(pr.store, rid + ".log"), "xb") as f:
        f.write(json.dumps({"base": head, "base_tree": base_tree, "started": time.time(), "project": pr.top}).encode() + b"\n")
    rec = pr.recording(rid)
    update(pr, env, [p for p in changed(pr, env) if p != hold])
    commit(pr, env, rec, "Before recording", "Uncommitted work when recording began")
    return rec


def repositories(folder, fresh):
    """Repositories a shell command run in `folder` may touch. The walk is cached; each session refreshes it."""
    cache = os.path.join(STORE, "under-" + hashlib.sha1(os.path.normcase(os.path.abspath(folder)).encode()).hexdigest()[:10] + ".json")
    if not fresh:
        try:
            with open(cache, encoding="utf-8") as f:
                return [Project(None, k) for k in json.load(f) if os.path.isdir(k[1])]
        except (OSError, ValueError, GitError):
            pass
    found = [pr for _, pr in discover(folder)]
    os.makedirs(STORE, exist_ok=True)
    with open(cache, "w", encoding="utf-8", newline="\n") as f:
        json.dump([pr.facts() for pr in found], f)
    return found


def note(**entry):
    if secret_file(entry.get("path", "")):
        return
    os.makedirs(STORE, exist_ok=True)
    with open(JOURNAL, "ab") as f:                          # one write per entry, so parallel hooks do not interleave
        f.write(json.dumps(dict(entry, t=time.time()), ensure_ascii=False).encode("utf-8", "replace") + b"\n")


def author(ev):
    """A subagent by its task; the main thread by its model, which only the session file states."""
    log = ev.get("transcript_path") or ""
    if ev.get("agent_id"):
        return agent_label(os.path.join(log[:-6], "subagents", f"agent-{ev['agent_id']}.meta.json"),
                           f"{ev.get('agent_type', 'agent')} {str(ev['agent_id'])[:4]}")
    try:
        with open(log, "rb") as f:
            f.seek(max(0, os.path.getsize(log) - 300_000))
            return model_name(re.findall(rb'"model":"(claude-[^"]+)"', f.read())[-1].decode())
    except (OSError, IndexError):
        return "Claude"


def hook(ev):
    kind, tool, given = ev.get("hook_event_name", ""), ev.get("tool_name", ""), ev.get("tool_input") or {}
    cwd, sid = ev.get("cwd") or ".", ev.get("session_id", "")
    try:
        if kind in ("SessionStart", "UserPromptSubmit"):    # whatever changed since the last event was not this session
            everywhere(repositories(cwd, kind == "SessionStart"), "Outside Claude", "Changed between prompts", "")
            text = typed(ev.get("prompt")) if kind == "UserPromptSubmit" else None
            if text:
                note(k="prompt", sid=sid, cwd=cwd, text=scrub(text, places=False)[:6000])
        elif tool == "Read":
            note(k="read", sid=sid, path=native(given["file_path"], cwd), who=author(ev))
        elif tool in FILE_TOOLS:
            path = os.path.join(cwd, given[FILE_TOOLS[tool]])
            pr = Project(os.path.dirname(path))
            rel = pr.prefix + os.path.basename(path)
            if not ignored(pr, rel):                        # .env and friends stay out of the store
                record(pr, author(ev), f"{tool} {rel}", sid, rel)
        elif tool in SHELL_TOOLS:
            who = author(ev)
            for path in shell_reads(given.get("command"), cwd):
                note(k="read", sid=sid, path=path, who=who)
            everywhere(repositories(cwd, False), who, f"{tool}: {given.get('description') or 'shell command'}", sid)
    except GitError as e:
        if "git project" not in str(e):                     # not a git project: nothing to record
            raise


def everywhere(prs, who, msg, sid):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda pr: record(pr, who, msg, sid), prs))


def record(pr, who, msg, sid, rel=None):
    os.makedirs(os.path.join(pr.store, "objects"), exist_ok=True)
    env = pr.env()
    with Lock(os.path.join(pr.store, "lock")):
        recs = pr.recordings()
        rec = recs[-1] if recs and recs[-1]["active"] else begin(pr, env, rel)
        if update(pr, env, [rel] if rel else changed(pr, env)):
            commit(pr, env, rec, who, msg + (f"\n\nSession: {sid}" if sid else ""))


def wire(target, on):
    base = os.path.expanduser("~") if target == "--user" else os.path.abspath(target)
    if not os.path.isdir(base):
        sys.exit(f"no such folder: {base}")
    path = os.path.join(base, ".claude", "settings.json" if target == "--user" else "settings.local.json")
    conf = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            conf = json.load(f)
    hooks = conf.setdefault("hooks", {})
    me = os.path.abspath(__file__).replace("\\", "/")
    for name in list(hooks):                                # remove ours, keep everyone else's
        for group in hooks[name]:
            group["hooks"] = [h for h in group.get("hooks", []) if me not in h.get("command", "")]
        hooks[name] = [g for g in hooks[name] if g["hooks"]]
        if not hooks[name]:
            del hooks[name]
    if on:
        run = {"type": "command", "command": f'"{sys.executable.replace(chr(92), "/")}" "{me}" hook', "timeout": 60}
        for name in ("SessionStart", "UserPromptSubmit"):
            hooks.setdefault(name, []).append({"hooks": [run]})
        hooks.setdefault("PostToolUse", []).append({"matcher": MATCHER, "hooks": [run]})
    if not hooks:
        del conf["hooks"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(conf, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(("Recording wired in " if on else "Recording removed from ") + path)


if __name__ == "__main__":
    if sys.argv[1:] == ["hook"]:
        try:
            hook(json.loads(sys.stdin.buffer.read().decode("utf-8")))
        except Exception:
            try:
                os.makedirs(STORE, exist_ok=True)
                with open(os.path.join(STORE, "errors.log"), "a", encoding="utf-8", newline="\n") as f:
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n")
            except OSError:
                pass
        sys.exit(0)
    if len(sys.argv) == 3 and sys.argv[1] in ("wire", "unwire"):
        wire(sys.argv[2], sys.argv[1] == "wire")
    else:
        sys.exit(__doc__)

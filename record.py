"""Records Claude Code's file changes as they happen.

    record.py hook                 called by Claude Code, with the hook event on stdin
    record.py wire <project>       add the hooks to <project>/.claude/settings.local.json
    record.py unwire <project>     take them out again
    (`--user` in place of <project> means ~/.claude/settings.json: every project)

The hook must never get in Claude's way: it prints nothing, always exits 0, and
puts its own failures in recordings/errors.log.
"""
import json
import os
import shutil
import sys
import time
import traceback

from gitcore import LIVE_MAIL, STORE, GitError, Project, git

FILE_TOOLS = {"Edit": "file_path", "MultiEdit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
SHELL_TOOLS = ("Bash", "PowerShell")
MATCHER = "|".join([*FILE_TOOLS, *SHELL_TOOLS])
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
        if p.endswith("/"):                                 # an embedded repository
            continue
        try:
            if os.path.getsize(full) > BIG:
                continue
        except OSError:
            pass                                            # deleted: --remove handles it
        keep.append(p)
    if keep:
        git([*QUIET, "update-index", "--add", "--remove", "-z", "--stdin"], cwd=pr.top, env=env,
            data="\0".join(keep).encode() + b"\0")


def changed(pr, env):
    a = git([*QUIET, "diff-files", "--name-only", "-z"], cwd=pr.top, env=env)
    b = git([*QUIET, "ls-files", "-o", "--exclude-standard", "-z"], cwd=pr.top, env=env)
    return [p for p in (a + b).decode("utf-8", "surrogateescape").split("\0") if p]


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
              data=msg.encode("utf-8", "replace")).decode().strip()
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


def hook(ev):
    tool, given = ev.get("tool_name", ""), ev.get("tool_input") or {}
    path = given.get(FILE_TOOLS[tool]) if tool in FILE_TOOLS else None
    if path:
        path = os.path.join(ev.get("cwd") or "", path)
    folder = os.path.dirname(path) if path else ev.get("cwd")
    try:
        pr = Project(folder)
    except GitError:
        return                                              # not a git project: nothing to record
    os.makedirs(os.path.join(pr.store, "objects"), exist_ok=True)
    env = pr.env()
    rel = pr.prefix + os.path.basename(path) if path else None
    with Lock(os.path.join(pr.store, "lock")):
        if rel and ignored(pr, rel):
            return                                          # .env and friends stay out of the store
        recs = pr.recordings()
        rec = recs[-1] if recs and recs[-1]["active"] else begin(pr, env, rel)
        if not tool:
            return
        kind = ev.get("agent_type")
        who = f"{kind} {str(ev.get('agent_id', ''))[:4]}".strip() if ev.get("agent_id") else "Claude"
        if rel:
            update(pr, env, [rel])
            commit(pr, env, rec, who, f"{tool} {rel}")
        else:
            update(pr, env, changed(pr, env))
            commit(pr, env, rec, who, f"{tool}: {given.get('description') or 'shell command'}")


def wire(target, on):
    base = os.path.expanduser("~") if target == "--user" else Project(target).top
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
        hooks.setdefault("SessionStart", []).append({"hooks": [run]})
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
        try:
            wire(sys.argv[2], sys.argv[1] == "wire")
        except GitError as e:
            sys.exit(str(e))
    else:
        sys.exit(__doc__)

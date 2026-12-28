"""Replays a project's events and compares the result with git's own copy of the files.

    python test/check_replay.py <project>

Checks the final state against the last commit or recorded change, then undoes everything and expects nothing left.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gitcore import Project, git, profile  # noqa: E402
from serve import Source  # noqa: E402


def pairs(s):
    return [s[i:i + 2] for i in range(0, len(s), 2)]


def step(files, ev, back):
    held = {}
    for c in ev["ch"]:                                      # lift everything out first: renames may chain
        a, b = c.get("from", c["p"]), c["p"]
        key = b if back else a
        if c["op"] != ("D" if back else "A"):
            held[id(c)] = files.pop(key)
    for c in ev["ch"]:
        lines = held.get(id(c), [])
        for at, gone, came in (reversed(c["h"]) if back else c["h"]):
            old, new = (pairs(came), pairs(gone)) if back else (pairs(gone), pairs(came))
            assert lines[at:at + len(old)] == old, (ev["id"], c["p"], at)
            lines[at:at + len(old)] = new
        if c["op"] != ("A" if back else "D"):
            files[c.get("from", c["p"]) if back else c["p"]] = lines
        else:
            assert not lines or c.get("bin"), (ev["id"], c["p"], "left over")


pr = Project(sys.argv[1])
src = Source("", pr)
evs, files = list(src.pending()), {}
tip = src.shown
for e in evs:
    step(files, e, False)
env = pr.read_env()
want = {}
rows = [r.split(b"\t", 1) for r in git(["ls-tree", "-r", "-z", tip], cwd=pr.top, env=env).split(b"\0")[:-1]]
rows = [(meta.split()[2], path) for meta, path in rows if meta.split()[1] == b"blob"]
if rows:
    data, at = git(["cat-file", "--batch"], cwd=pr.top, env=env, data=b"\n".join(s for s, _ in rows) + b"\n"), 0
    for _, path in rows:
        eol = data.index(b"\n", at)
        size = int(data[at:eol].split()[2])
        blob, at = data[eol + 1:eol + 1 + size], eol + size + 2
        rows = blob.decode("utf-8", "replace").split("\n")
        want[path.decode("utf-8", "replace")] = None if b"\0" in blob[:8000] else [profile(r) for r in (rows[:-1] if rows[-1] == "" else rows)]
assert set(files) == set(want), set(files) ^ set(want)
bad = [p for p in want if want[p] is not None and files[p] != want[p]]
assert not bad, bad[:5]
for e in reversed(evs):
    step(files, e, True)
assert not files, list(files)[:5]
print(f"ok: {len(evs)} events, {len(want)} files, exact forwards and backwards")

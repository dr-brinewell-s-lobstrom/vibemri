"""Prints what the viewer is sent for a folder, newest last:  python test/list_events.py <folder> [how many]"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gitcore import discover  # noqa: E402
from serve import Source, follow  # noqa: E402

rows, ids = [], {None: "-"}
for e in follow(sys.argv[1], [Source(r, p) for r, p in discover(sys.argv[1])]):
    if e and e.get("ready"):
        break
    if e.get("k") == "prompt":
        ids[e["id"]] = f"P{len(ids)}"
        rows.append(f"{ids[e['id']]} PROMPT {e['text'][:60]!r} led to {e['n']}")
    elif e.get("k") == "push":
        rows.append(f"  * PUSH {e['commits']} commits to {e['link']}{' (first)' if e['first'] else ''}")
    else:
        rows.append(f"    {e.get('k', 'change'):6} {e['who']:22} {e.get('p') or [c['p'] for c in e['ch']]}  {e.get('msg', '')}  <- {ids.get(e['turn'], '?')}")
print("\n".join(rows[-int(sys.argv[2]) if len(sys.argv) > 2 else 0:]))

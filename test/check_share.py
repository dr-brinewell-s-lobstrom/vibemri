"""Compares what a running viewer sends in Private and in Share:  python test/check_share.py <folder> <repo|repo> [word that must not appear ...]"""
import collections, json, os, sys, urllib.parse, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from redact import scrub  # noqa: E402
def feed(mode):
    q, out = urllib.parse.urlencode({"path": sys.argv[1], "repos": sys.argv[2], "mode": mode}), []
    for line in urllib.request.urlopen("http://127.0.0.1:2001/api/events?" + q, timeout=40):
        if line.strip():
            e = json.loads(line)
            if e.get("ready"):
                return out
            out.append(e)
a, b, left = feed("private"), feed("share"), {}
for e in b:
    scrub((e.get("text") or "") + (e.get("msg") or ""), left)
print(sys.argv[1], len(a), "events private,", len(b), "shared | prompts with text:", sum(bool(e.get("text")) for e in a), "private,", sum(bool(e.get("text")) for e in b), "shared")
print("  shared names", collections.Counter(e["who"] for e in b if e.get("who")).most_common(6))
print("  shared messages", dict(collections.Counter("hidden" if e["msg"] == "Unpublished change" else "shown" for e in b if "msg" in e)), "| sensitive left", left,
      "| forbidden words", [w for w in sys.argv[3:] if w in json.dumps(b)])

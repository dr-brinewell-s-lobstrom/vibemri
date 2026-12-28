"""Searches everything a repository ever committed for keys and tokens. Prints kinds, counts and files, never values."""
import collections, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from redact import RULES  # noqa: E402
KINDS = {n: r for n, r in RULES if n in ("private key", "ssh public key", "known token", "Discord token", "password in a URL", "user@host", "public IP address")}
p = subprocess.Popen(["git", "-C", sys.argv[1], "log", "--all", "-p", "-U0", "--no-color", "--no-textconv", "--format="], stdout=subprocess.PIPE)
name, hits = "", collections.defaultdict(set)
for raw in p.stdout:
    if raw.startswith(b"+++ b/"):
        name = raw[6:].decode("utf-8", "replace").strip()
    elif raw.startswith(b"+") and len(raw) < 20000:
        line = raw.decode("utf-8", "replace")
        for kind, rule in KINDS.items():
            if ("@" in line if kind in ("user@host", "password in a URL") else True) and rule.search(line):
                hits[kind].add(name)
print(sys.argv[1], {k: (len(v), sorted(v)[:6]) for k, v in hits.items()} or "nothing found")

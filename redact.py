"""Keeps secrets out of what VibeMRI stores and shows.

Keys, tokens and passwords are removed always, before anything is stored: a map has no
use for them. Addresses of machines are kept for private use and removed for sharing."""
import math
import os
import re

HOLE = "[removed]"
PLACES = ("user@host", "public IP address")
RULES = [  # (what it is, pattern); a group named `s` is the part to remove, otherwise the whole match
    ("private key", r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"),
    ("ssh public key", r"\b(?:ssh-(?:rsa|ed25519|dss)|ecdsa-sha2-\S+) [A-Za-z0-9+/=]{40,}"),
    ("known token", r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|AIza[\w-]{30,}|dop_v1_\w{20,}|hf_\w{20,}|npm_\w{20,}|(?:sk|pk|rk)_(?:live|test)_\w{10,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*)"),
    ("Discord token", r"\b[MNO][A-Za-z\d_-]{23,27}\.[\w-]{6}\.[\w-]{27,}"),
    ("password in a URL", r"\b[a-z][a-z0-9+.-]*://[^\s/:@]*:(?P<s>[^\s/@]+)@"),
    ("authorization header", r"(?i)\b(?:bearer|basic)\s+(?P<s>[A-Za-z0-9._~+/=-]{12,})"),
    ("named secret", r"""(?i)\b[\w-]*(?:passw(?:or)?d|passphrase|passwd|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?key|private[_-]?key|token|credential)s?["']?\s*(?:=|:|\bis\b)\s*["']?(?!\[removed)(?P<s>[^\s"',;)]{4,})"""),
    ("password option", r"""(?i)(?:--password|--pass|--token|sshpass -p)[= ]["']?(?P<s>[^\s"']+)"""),
    ("user@host", r"\b[\w.-]+@(?:\d{1,3}(?:\.\d{1,3}){3}|[\w-]+(?:\.[\w-]+)*\.[a-z]{2,})\b"),
    ("public IP address", r"\b(?!(?:10|127|0)\.|192\.168\.|169\.254\.|172\.(?:1[6-9]|2\d|3[01])\.|255\.)(?:[1-9]\d?|1\d\d|2[0-4]\d|25[0-5])(?:\.(?:\d{1,2}|1\d\d|2[0-4]\d|25[0-5])){3}\b(?!\.\d)"),
]
RULES = [(n, re.compile(p, re.S)) for n, p in RULES]
LONG = re.compile(r"(?<![\w/.\\-])[A-Za-z0-9+_-]{32,}={0,2}(?![\w/.\\-])")
FILES = re.compile(r"""(?ix)(^|/)(\.env[^/]*|\.netrc|\.pgpass|\.npmrc|\.pypirc|\.git-credentials|id_(rsa|dsa|ecdsa|ed25519)[^/]*|authorized_keys|known_hosts
    |[^/]*\.(pem|key|ppk|p12|pfx|jks|keystore|kdbx|ovpn|tfstate)|[^/]*(credential|secret|passw(or)?d)s?[^/]*\.(json|ya?ml|toml|ini|conf|cfg|txt|env|md)|[^/]*service[-_]?account[^/]*\.json)$|(^|/)\.(ssh|aws|gnupg|kube|docker)/""")


def _random(s):
    """Looks machine-made: long, mixed, and not a hash git would print."""
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", s) or not (re.search(r"\d", s) and re.search(r"[a-z]", s) and re.search(r"[A-Z]", s)):
        return False
    return -sum(s.count(c) / len(s) * math.log2(s.count(c) / len(s)) for c in set(s)) > 4.2


def scrub(text, found=None, places=True):
    def cut(name):
        def one(m):
            if found is not None:
                found[name] = found.get(name, 0) + 1
            if "s" in m.re.groupindex:
                a, b = m.start("s") - m.start(), m.end("s") - m.start()
                return m[0][:a] + HOLE + m[0][b:]
            return HOLE
        return one
    for name, rule in RULES:
        if name in PLACES and not places:
            continue
        text = rule.sub(cut(name), text)
    return LONG.sub(lambda m: cut("random-looking string")(m) if _random(m[0]) else m[0], text or "")


def blanker(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "blank-words.txt")):
    """A function that blanks the words listed in blank-words.txt, one per line, in any case: your own name, say."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            words = sorted({w.strip() for w in f if w.strip()}, key=len, reverse=True)
    except FileNotFoundError:
        words = []
    if not words:
        return lambda text: text
    rule = re.compile("|".join(r"\s+".join(map(re.escape, w.split())) for w in words), re.I)
    return lambda text: rule.sub(HOLE, text)


def carries_secret(data):
    """Does this file hold an actual key or token? Only the unmistakable kinds: passwords in prose are not looked for."""
    text = data.decode("utf-8", "replace")
    return any(rule.search(text) for name, rule in RULES if name in ("private key", "known token", "Discord token"))


def secret_file(path):
    return bool(FILES.search(path.replace("\\", "/")))

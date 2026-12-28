"""Builds CodeMRI.zip for sharing, and README.md from CODEMRI.md:  python package.py

Only the files listed here go in. recordings/, videos/, sample/ and the working
notes never do. It refuses to write the zip if anything personal turns up.
"""
import glob
import os
import re
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = ["LICENSE", "codemri.sh", "serve.py", "gitcore.py", "sessions.py", "redact.py", "record.py", "winfront.py", "make_sample.py",
         "web/index.html", "web/app.js", "web/map.js", "web/film.js", "web/style.css", "web/logo.jpg", "web/mark.png",
         "test/check_replay.py", "test/check_secrets.py", "test/check_share.py", "test/hook_time.py", "test/list_events.py",
         "test/scan_history.py", "test/shot.mjs", "examples/share.jpg", "examples/private.jpg"]


def personal():
    """What must not appear: this machine's own paths and user name, plus any words in personal-words.txt (not in git)."""
    up = os.path.dirname(HERE).replace("\\", "/")
    words = [os.path.basename(os.path.expanduser("~")), up, up.replace("/", "\\"), re.sub(r"^([A-Za-z]):", lambda m: "/" + m[1].lower(), up)]
    try:
        with open(os.path.join(HERE, "personal-words.txt"), encoding="utf-8") as f:
            words += [w.strip() for w in f if w.strip()]
    except FileNotFoundError:
        print("Note: no personal-words.txt, so only this machine's paths and user name are checked for.")
    return re.compile("|".join(re.escape(w) for w in words if len(w) > 2), re.I)


START = """## Getting started

You need [Git](https://git-scm.com) and [Python](https://www.python.org) 3.9 or later. There is nothing to install.

```bash
python make_sample.py            # optional: builds a fictional project to try, sample/runabout
python serve.py                  # opens http://127.0.0.1:2001/ in your browser
```

Use `python3` on macOS and Linux. Any project you have cloned in full will open; a ZIP download or a shallow clone lacks the history. Prompts appear if you use Claude Code on this machine.

With bash, `codemri.sh` does the same and more:

"""


GITHUB = "https://github.com/dr-brinewell-s-lobstrom/codemri/blob/main/"


def readme():
    with open(os.path.join(HERE, "CODEMRI.md"), encoding="utf-8") as f:
        s = f.read()
    s = re.sub(r"\n\(Working names before this:.*?\)\n", "", s)
    s = s.replace("](logo.png)", "](web/logo.jpg)").replace("## Use\n\n", START)
    s = s.replace("/c/tos/codemri/codemri.sh", "./codemri.sh").replace("/c/tos/D", "path/to/project")
    s += "\n\n## License\n\n[MIT](LICENSE)\n"
    return re.sub(r"\n{3,}", "\n\n", s).rstrip() + "\n"


def main():
    bad = personal()
    items = {f: open(os.path.join(HERE, f), "rb").read() for f in FILES}
    items["README.md"] = readme().encode()
    with open(os.path.join(HERE, "README.md"), "wb") as f:      # the same page greets visitors on GitHub
        f.write(items["README.md"])
    # The videos are too big for the zip, so there the links lead to GitHub.
    items["README.md"] = re.sub(rb"\]\((examples/[^)]+\.mp4)\)", b"](" + GITHUB.encode() + rb"\1)", items["README.md"])
    for name, data in items.items():
        if name.endswith((".jpg", ".png")):
            continue
        for n, line in enumerate(data.decode("utf-8").splitlines(), 1):
            if bad.search(line):
                sys.exit(f"Not written: {name}:{n} looks personal: {line.strip()[:100]}")
    extra = [f for f in glob.glob(os.path.join(HERE, "*.py")) if os.path.basename(f) not in [*FILES, "package.py"]]
    if extra:
        print("Left out, not on the list:", *map(os.path.basename, extra))
    out = os.path.join(HERE, "CodeMRI.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in sorted(items.items()):
            info = zipfile.ZipInfo("CodeMRI/" + name, (2026, 1, 1, 0, 0, 0))
            info.compress_type, info.create_system = zipfile.ZIP_DEFLATED, 3
            info.external_attr = (0o755 if name.endswith(".sh") else 0o644) << 16
            z.writestr(info, data)
    print(f"{out}: {len(items)} files, {os.path.getsize(out) // 1024} KB")


if __name__ == "__main__":
    main()

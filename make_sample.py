"""Generate a fictional git project with a believable history.

    python make_sample.py [dest]        default: sample/runabout beside this file

The project is "runabout", an invented shuttlecraft flight computer. History is
written through `git fast-import`, so ~170 commits take about a second. The seed
is fixed: the same script always produces the same project.
"""
import os
import random
import shutil
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
R = random.Random(1701)

CREW = {
    "tamsin": ("Tamsin Okoro", "tamsin@runabout.example"),
    "bex": ("Bex Halloran", "bex@runabout.example"),
    "ilya": ("Ilya Marchetti", "ilya@runabout.example"),
    "noor": ("Noor Castellan", "noor@runabout.example"),
    "bot": ("deps-bot", "bot@runabout.example"),
}
NOUNS = ("vector course heading beacon sector packet frame buffer channel signal probe array "
         "field shield thruster burn orbit window contact track sweep manifest station docking").split()
VERBS = ("plot resolve align sample decode encode merge clamp project update emit poll "
         "calibrate track lock release queue flush verify blend").split()


def ident():
    return R.choice(VERBS) + "_" + R.choice(NOUNS)


def py_block():
    out = [f"def {ident()}({', '.join(R.sample(NOUNS, R.randint(1, 3)))}):"]
    if R.random() < .6:
        out.append(f'    """{R.choice(VERBS).title()} the {R.choice(NOUNS)} against the {R.choice(NOUNS)}."""')
    depth = 1
    for _ in range(R.randint(3, 14)):
        pad = "    " * depth
        k = R.random()
        if k < .18 and depth < 4:
            out.append(f"{pad}for {R.choice(NOUNS)} in {R.choice(NOUNS)}s:")
            depth += 1
        elif k < .34 and depth < 4:
            out.append(f"{pad}if {R.choice(NOUNS)}.{R.choice(NOUNS)} > {R.randint(1, 900)}:")
            depth += 1
        else:
            out.append(f"{pad}{R.choice(NOUNS)} = {ident()}({R.choice(NOUNS)}, {R.choice(NOUNS)}={R.randint(0, 99)})")
            if depth > 1 and R.random() < .4:
                depth -= 1
    out += [f"    return {R.choice(NOUNS)}", "", ""]
    return out


def js_block():
    out = [f"export function {ident()}({', '.join(R.sample(NOUNS, 2))}) {{"]
    for _ in range(R.randint(3, 11)):
        if R.random() < .3:
            out += [f"  if ({R.choice(NOUNS)}.{R.choice(NOUNS)}) {{", f"    {ident()}({R.choice(NOUNS)});", "  }"]
        else:
            out.append(f"  const {R.choice(NOUNS)}{R.randint(1, 9)} = {ident()}({R.choice(NOUNS)}, {R.randint(0, 99)});")
    return out + [f"  return {R.choice(NOUNS)};", "}", ""]


def css_block():
    return [f".{R.choice(NOUNS)}-{R.choice(NOUNS)} {{"] + \
        [f"  {R.choice(['margin', 'padding', 'gap', 'width', 'opacity'])}: {R.randint(0, 48)}px;"
         for _ in range(R.randint(2, 6))] + ["}", ""]


def md_block():
    out = [f"## {R.choice(VERBS).title()} the {R.choice(NOUNS)}", ""]
    for _ in range(R.randint(1, 3)):
        out.append(" ".join(R.choice(NOUNS + VERBS) for _ in range(R.randint(9, 24))).capitalize() + ".")
    return out + [""]


def json_block():
    return [f'    "{R.choice(NOUNS)}-{R.choice(NOUNS)}-{R.randint(1, 999)}": {{',
            f'      "version": "{R.randint(0, 9)}.{R.randint(0, 20)}.{R.randint(0, 9)}",',
            f'      "integrity": "sha512-{R.getrandbits(200):x}"', "    },"]


def block(path):
    ext = path.rsplit(".", 1)[-1]
    return {"py": py_block, "js": js_block, "css": css_block, "md": md_block, "json": json_block}[ext]()


class Repo:
    def __init__(self):
        self.files, self.commits, self.t = {}, [], 1735725600
        self.ops = []

    def new(self, path, blocks):
        self.files[path] = [l for _ in range(blocks) for l in block(path)]
        self.ops.append(("M", path))

    def grow(self, path, blocks=1):
        lines = self.files[path]
        for _ in range(blocks):
            tops = [i for i, l in enumerate(lines) if l and not l[0].isspace()] or [0]
            at = R.choice(tops + [len(lines)])
            lines[at:at] = block(path)
        self.ops.append(("M", path))

    def tweak(self, path, n=4):
        lines = self.files[path]
        for _ in range(n):
            i = R.randrange(len(lines))
            fresh = [l for l in block(path) if l.strip()]
            pad = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
            lines[i] = pad + R.choice(fresh).strip()
        self.ops.append(("M", path))

    def cut(self, path, frac=.3):
        lines = self.files[path]
        n = max(1, int(len(lines) * frac))
        at = R.randrange(max(1, len(lines) - n))
        del lines[at:at + n]
        self.ops.append(("M", path))

    def move(self, a, b):
        self.files[b] = self.files.pop(a)
        self.ops.append(("R", a, b))

    def drop(self, path):
        del self.files[path]
        self.ops.append(("D", path))

    def commit(self, who, msg, hours=None):
        self.t += int(3600 * (hours if hours is not None else R.expovariate(1 / 46)) + R.randint(60, 2400))
        snap = {op[-1]: "\n".join(self.files[op[-1]]) + "\n" for op in self.ops if op[0] != "D" and op[-1] in self.files}
        self.commits.append((who, msg, self.t, list(self.ops), snap))
        self.ops = []


def story():
    r = Repo()
    r.new("README.md", 2); r.commit("tamsin", "Initial commit: runabout flight computer")
    r.new("src/main.py", 2); r.new("src/config.py", 1); r.commit("tamsin", "Boot sequence and config loader")
    for n in ("course", "vectors", "autopilot"):
        r.new(f"src/nav/{n}.py", R.randint(2, 5)); r.commit("tamsin", f"nav: add {n}")
    for n in ("array", "sweep", "contacts"):
        r.new(f"src/sensors/{n}.py", R.randint(2, 4)); r.commit("ilya", f"sensors: add {n}")
    r.new("tests/test_nav.py", 3); r.new("tests/test_sensors.py", 2); r.commit("ilya", "Cover nav and sensors with tests")

    def churn(paths, who, n, msgs):
        for _ in range(n):
            for p in R.sample(paths, min(len(paths), R.choice([1, 1, 1, 2, 3]))):
                R.choice([lambda: r.grow(p), lambda: r.grow(p, 2), lambda: r.tweak(p), lambda: r.tweak(p, 9),
                          lambda: r.cut(p, .12)])()
            r.commit(R.choice(who), R.choice(msgs))

    def under(*pre):
        return [p for p in r.files if p.startswith(pre) and not p.endswith(".json")]

    churn(under("src/"), ["tamsin", "ilya"], 18, ["Tighten heading tolerance", "Handle empty sweep", "Fix drift at low thrust",
                                                  "Refine contact filter", "Name things properly"])
    for n in ("bridge", "panel", "viewport", "alerts"):
        r.new(f"ui/{n}.js", R.randint(2, 5))
    r.new("ui/styles.css", 7); r.commit("bex", "First pass at the bridge display")
    r.new("package.json", 2); r.new("package-lock.json", 160); r.commit("bex", "Add build tooling")
    churn(under("ui/"), ["bex"], 16, ["Alert banner states", "Viewport resize", "Panel spacing", "Dim the display at rest"])
    for n in ("hail", "codec", "relay"):
        r.new(f"src/comms/{n}.py", R.randint(2, 6)); r.commit("noor", f"comms: add {n}")
    r.new("tests/test_comms.py", 3); r.new("docs/comms.md", 3); r.new("docs/navigation.md", 4); r.commit("noor", "Document comms and navigation")
    churn(under("src/", "tests/"), ["tamsin", "ilya", "noor"], 26, ["Retry dropped packets", "Course correction under load",
                                                                    "Sensor blending", "Split long function", "Fix off-by-one in sweep window"])
    for p in list(under("src/")):
        r.move(p, p.replace("src/", "runabout/", 1))
        r.tweak(p.replace("src/", "runabout/", 1), 2)
    r.commit("tamsin", "Rename src/ to runabout/ ahead of packaging")
    r.tweak("package-lock.json", 220); r.grow("package-lock.json", 40); r.commit("bot", "Bump 31 dependencies", 5)
    r.new("runabout/nav/legacy_autopilot.py", 1)
    r.files["runabout/nav/legacy_autopilot.py"] = list(r.files["runabout/nav/autopilot.py"])
    r.cut("runabout/nav/autopilot.py", .7); r.grow("runabout/nav/autopilot.py", 5)
    r.commit("tamsin", "Rewrite autopilot, keep the old one while we compare")
    churn(under("runabout/", "ui/", "tests/"), ["tamsin", "bex", "ilya", "noor"], 34,
          ["Docking approach", "Beacon lock indicator", "Smooth thruster ramp", "Cache resolved courses", "Trim allocations in codec"])
    r.drop("runabout/nav/legacy_autopilot.py"); r.commit("tamsin", "Remove legacy autopilot")
    for n in ("shields", "power", "transporter"):
        r.new(f"runabout/engineering/{n}.py", R.randint(3, 7)); r.new(f"ui/panels/{n}.js", R.randint(2, 4))
        r.commit(R.choice(["ilya", "noor"]), f"engineering: {n} with panel")
    r.tweak("package-lock.json", 160); r.cut("package-lock.json", .15); r.commit("bot", "Bump 18 dependencies", 5)
    churn(under("runabout/engineering", "ui/panels", "tests/", "docs/"), ["ilya", "noor", "bex"], 26,
          ["Power budget per subsystem", "Transporter interlock", "Shield harmonics", "Document the interlock", "Panel for power draw"])
    # The surprise worth noticing: a "small UI fix" that reaches into comms and power.
    r.tweak("ui/alerts.js", 3); r.tweak("runabout/comms/codec.py", 30); r.cut("runabout/engineering/power.py", .35)
    r.grow("runabout/config.py", 3); r.commit("bex", "Small fix to alert colour")
    churn(under("runabout/", "ui/", "docs/", "README"), ["tamsin", "bex", "ilya", "noor"], 18,
          ["Release notes", "Final tuning", "Fix codec regression", "Restore power budget checks", "Polish docking view"])
    r.commit("tamsin", "Tag 1.0")
    return r


def write(repo, dest):
    if os.path.exists(dest):
        if not os.path.isdir(os.path.join(dest, ".git")) or not os.path.exists(os.path.join(dest, ".git", "cartography-sample")):
            sys.exit(f"{dest} exists and was not made by this script; not touching it.")

        def force(fn, path, _exc):          # git marks objects read-only on Windows
            os.chmod(path, stat.S_IWRITE)
            fn(path)
        shutil.rmtree(dest, onexc=force) if sys.version_info >= (3, 12) else shutil.rmtree(dest, onerror=force)
    os.makedirs(dest)
    subprocess.run(["git", "init", "-q", "-b", "main", dest], check=True)
    open(os.path.join(dest, ".git", "cartography-sample"), "w").close()
    subprocess.run(["git", "-C", dest, "config", "core.autocrlf", "false"], check=True)
    out = []
    for who, msg, t, ops, snap in repo.commits:
        name, mail = CREW[who]
        m = msg.encode()
        out.append(f"commit refs/heads/main\ncommitter {name} <{mail}> {t} +0000\ndata {len(m)}\n".encode() + m + b"\n")
        for op in ops:
            if op[0] == "D":
                out.append(f"D {op[1]}\n".encode())
            elif op[0] == "R":
                out.append(f"R {op[1]} {op[2]}\n".encode())
        for path, text in snap.items():
            b = text.encode()
            out.append(f"M 100644 inline {path}\ndata {len(b)}\n".encode() + b + b"\n")
        out.append(b"\n")
    subprocess.run(["git", "-C", dest, "fast-import", "--quiet"], input=b"".join(out), check=True)
    subprocess.run(["git", "-C", dest, "reset", "-q", "--hard", "main"], check=True)


if __name__ == "__main__":
    dest = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "sample", "runabout")
    repo = story()
    write(repo, dest)
    print(f"{dest}: {len(repo.commits)} commits, {len(repo.files)} files, "
          f"{sum(map(len, repo.files.values()))} lines")

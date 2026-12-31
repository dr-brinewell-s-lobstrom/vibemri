"""Fake secrets go in; none may come out of the filter, the journal, the recordings or the viewer's feed."""
import json, os, subprocess, sys, tempfile, shutil
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from redact import blanker, scrub, secret_file  # noqa: E402
KEY = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH " + "PRIVATE KEY-----"
FAKES = {KEY: "b3BlbnNz", "root@203.0.114.9": "203.0.114.9", "ssh me@box.example.com": "me@box", "password: hunter2x": "hunter2x", "the password is swordfish": "swordfish",
         "MYSQL_PASSWORD=Zq81kdl": "Zq81kdl", "sk-ant-" + "api03-abcdefghijklmnop123": "abcdefghijkl", "https://bob:tiger99@host/x": "tiger99", "Bearer abcdef1234567890": "abcdef123456",
         "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3z": "aB3dE5fG7"}
for text, bad in FAKES.items():
    assert bad not in scrub("see " + text + " ok"), text[:20]
for text in ("read docs/PLAN.md at 192.168.1.20", "commit 0123456789abcdef0123456789abcdef01234567", "raise max tokens and fix scripts/build.sh"):
    assert scrub(text) == text, scrub(text)
assert all(map(secret_file, ("a/.env", "C:/x/.ssh/config", "k/server.pem", "id_ed25519", "db_password.txt"))) and not any(map(secret_file, ("a/keyboard.gd", "tokens.py", "secret_door.gd")))
tmp = tempfile.mkdtemp(prefix="vibemri-")
try:
    with open(os.path.join(tmp, "words.txt"), "w") as f:
        f.write("Ann\nAnn Example\n\n")
    assert blanker(os.path.join(tmp, "words.txt"))("ann@PC, ANN  example") == "[removed]@PC, [removed]" and blanker(os.path.join(tmp, "none"))("Ann") == "Ann"
    top, store = os.path.join(tmp, "p"), os.path.join(tmp, "s")
    env = dict(os.environ, VIBEMRI_STORE=store)
    for a in (["init", "-q", top], ["-C", top, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "start"]):
        subprocess.run(["git", *a], check=True)
    def fire(**ev):
        subprocess.run([sys.executable, os.path.join(ROOT, "record.py"), "hook"], input=json.dumps(dict(ev, cwd=top, session_id="s1")).encode(), env=env, check=True)
    fire(hook_event_name="SessionStart")
    fire(hook_event_name="UserPromptSubmit", prompt="deploy with " + " and ".join(FAKES))
    for name, body in {"ok.txt": "fine\n", "server.pem": "anything\n", "notes.txt": KEY + "\n"}.items():
        with open(os.path.join(top, name), "w") as f:
            f.write(body)
    with open(os.path.join(top, "b.txt"), "w") as f:
        f.write("b\n")
    fire(tool_name="Bash", tool_input={"command": "cat server.pem", "description": "login password=hunter2x"})
    feed = subprocess.run([sys.executable, os.path.join(ROOT, "test", "list_events.py"), top], env=env, capture_output=True, text=True).stdout
    assert "ok.txt" in feed and "server.pem" not in feed and "notes.txt" not in feed, feed
    from gitcore import clean_env
    raw = open(os.path.join(store, "journal.jsonl"), encoding="utf-8").read() + feed
    repo = next(d for d in os.listdir(store) if d.startswith("p-"))
    objs = os.path.join(store, repo, "objects")
    ids = [a + b for a in os.listdir(objs) if len(a) == 2 for b in os.listdir(os.path.join(objs, a))]
    for i in ids:
        raw += subprocess.run(["git", "cat-file", "-p", i], cwd=top, env=clean_env({"GIT_OBJECT_DIRECTORY": objs}), capture_output=True).stdout.decode("utf-8", "replace")
    assert not os.path.exists(os.path.join(store, "errors.log")), open(os.path.join(store, "errors.log")).read()
    PLACES = ("root@203.0.114.9", "ssh me@box.example.com")
    for text, bad in FAKES.items():
        assert text in PLACES or bad not in raw, "leaked: " + text[:20]
    fire(tool_name="Write", tool_input={"file_path": os.path.join(top, "b.txt")}, agent_id="abcd", agent_type="secret plan")
    os.environ["VIBEMRI_STORE"] = store
    import gitcore, sessions, serve
    gitcore.STORE = sessions.STORE = store
    sessions.JOURNAL = os.path.join(store, "journal.jsonl")
    src = [serve.Source("", gitcore.Project(top))]
    fit, seen = serve.Share(src), []
    for e in serve.follow(top, src):
        if e and e.get("ready"):
            break
        seen.append(fit(e))
    words = json.dumps(seen)
    assert any(e.get("k") == "prompt" for e in seen) and any(e.get("msg") == "Unpublished change" for e in seen)
    for bad in [*FAKES.values(), "deploy with", "secret plan", "login", '"start"', '"t"']:
        assert bad not in words.replace('"t":', ""), "shared: " + bad[:12]
    print(f"ok: {len(FAKES)} fake secrets, no credential in the journal or {len(ids)} stored objects; nothing private in the shared feed")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

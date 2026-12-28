"""Times the recorder hook against real projects, in a throwaway store, and confirms the projects' git data is untouched."""
import json, os, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def sig(top):
    g = os.path.join(top, ".git")
    return {n: os.stat(os.path.join(g, n)).st_mtime_ns for n in ("HEAD", "index", "config", "refs", "objects") if os.path.exists(os.path.join(g, n))}
def fire(**ev):
    t = time.perf_counter()
    subprocess.run([sys.executable, os.path.join(ROOT, "record.py"), "hook"], input=json.dumps(ev).encode(), check=True)
    return round(time.perf_counter() - t, 2)
for top in sys.argv[1:]:
    before = sig(top)
    f = next(e.path for e in os.scandir(top) if e.is_file() and not e.name.startswith("."))
    print(top, "| start", fire(hook_event_name="SessionStart", cwd=top),
          "| shell", fire(tool_name="Bash", tool_input={"description": "t"}, cwd=top), fire(tool_name="Bash", tool_input={"description": "t"}, cwd=top),
          "| prompt", fire(hook_event_name="UserPromptSubmit", prompt="t", cwd=top), "| read", fire(tool_name="Read", tool_input={"file_path": f}, cwd=top),
          "| edit", fire(tool_name="Edit", tool_input={"file_path": f}, cwd=top), "| untouched", before == sig(top))

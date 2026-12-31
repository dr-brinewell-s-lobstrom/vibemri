"""Asks the running viewer to show a file, and checks Explorer really is in front. Closes its window and gives focus back."""
import ctypes, json, os, subprocess, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import winfront as w  # noqa: E402
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))).replace("\\", "/")
u = w.u
u.PostMessageW.argtypes = [w.wintypes.HWND, w.wintypes.UINT, w.wintypes.WPARAM, w.wintypes.LPARAM]
def one(plain):
    was, before = u.GetForegroundWindow(), w.explorers()
    if plain:
        subprocess.Popen(f'explorer.exe /select,"{os.path.normpath(ROOT + "/sample/runabout/README.md")}"')
    else:
        r = urllib.request.Request("http://127.0.0.1:2001/api/reveal", method="POST", headers={"Sec-Fetch-Site": "same-origin"},
                                   data=json.dumps({"path": ROOT + "/sample/runabout", "file": "README.md"}).encode())
        urllib.request.urlopen(r).read()
    t, new, front = time.time(), None, None
    while time.time() - t < 4:
        new = next((h for h in w.explorers() if h not in before), None)
        if new and u.GetForegroundWindow() == new:
            front = round(time.time() - t, 2)
            break
        time.sleep(.03)
    if new:
        u.PostMessageW(new, 0x10, 0, 0)
    time.sleep(.4)
    if was:
        u.keybd_event(0xE8, 0, 0, 0); u.keybd_event(0xE8, 0, 2, 0); u.SetForegroundWindow(was)
    return {"opened": bool(new), "in front after s": front}
print("without help:", one(True)); time.sleep(.5)
for _ in range(3):
    print("VibeMRI:", one(False)); time.sleep(.5)

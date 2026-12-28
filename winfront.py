"""Brings a newly opened File Explorer window to the front. Windows only."""
import ctypes
import time
from ctypes import wintypes

u = ctypes.WinDLL("user32")
EACH = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
u.EnumWindows.argtypes = [EACH, wintypes.LPARAM]
u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u.GetForegroundWindow.restype = wintypes.HWND
for name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
    getattr(u, name).argtypes = [wintypes.HWND]
u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
u.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]


def explorers():
    """Open Explorer windows, frontmost first."""
    out = []

    def one(h, _):
        name = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, name, 64)
        if name.value == "CabinetWClass" and u.IsWindowVisible(h):
            out.append(h)
        return True
    u.EnumWindows(EACH(one), 0)
    return out


def bring(before, wait=4.0):
    """Wait for an Explorer window that was not in `before`, and put it in front. True if it got there."""
    end, new = time.time() + wait, None
    while not new and time.time() < end:
        time.sleep(.05)
        new = next((h for h in explorers() if h not in before), None)
    new = new or next(iter(explorers()), None)      # it may have opened as a tab in one already there
    if not new:
        return False
    for _ in range(8):
        if u.GetForegroundWindow() == new:
            return True
        if u.IsIconic(new):
            u.ShowWindow(new, 9)
        # Windows lets the program behind the latest input choose the front window. Key 0xE8 is unassigned: nothing reacts to it.
        u.keybd_event(0xE8, 0, 0, 0)
        u.keybd_event(0xE8, 0, 2, 0)
        u.SetForegroundWindow(new)
        time.sleep(.08)
    return u.GetForegroundWindow() == new

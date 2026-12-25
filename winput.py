"""Windows-Teil: globaler Hotkey, Kopier-Tastendruck, Zwischenablage, Monitor-Infos."""
import ctypes
import threading
import time
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10}
MOD = {"alt": 1, "ctrl": 2, "shift": 4}
WM_HOTKEY, WM_TIMER = 0x0312, 0x0113
HK_CHECK, HK_ESC, HK_SEARCH = 1, 2, 3

ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD), ("time", w.DWORD), ("extra", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD), ("flags", w.DWORD), ("time", w.DWORD),
                ("extra", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _U)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]


user32.GetForegroundWindow.restype = w.HWND
user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetClipboardData.restype = w.HANDLE
user32.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
user32.SetClipboardData.restype = w.HANDLE
user32.OpenClipboard.argtypes = [w.HWND]
user32.MonitorFromPoint.argtypes = [w.POINT, w.DWORD]
user32.MonitorFromPoint.restype = w.HANDLE
user32.GetMonitorInfoW.argtypes = [w.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.GetParent.argtypes = [w.HWND]
user32.GetParent.restype = w.HWND
user32.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
user32.SetWindowLongW.argtypes = [w.HWND, ctypes.c_int, w.LONG]
user32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
kernel32.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = w.HANDLE
kernel32.GlobalLock.argtypes = [w.HANDLE]
kernel32.GlobalLock.restype = w.LPVOID
kernel32.GlobalUnlock.argtypes = [w.HANDLE]
kernel32.CreateMutexW.restype = w.HANDLE


def dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def already_running():
    kernel32.CreateMutexW(None, False, "poe2-preischeck")
    return ctypes.get_last_error() == 183


def foreground_title():
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(user32.GetForegroundWindow(), buf, 256)
    return buf.value


def is_down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def cursor():
    p = w.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def work_area(x, y):
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromPoint(w.POINT(x, y), 2), ctypes.byref(mi))
    r = mi.rcWork
    return r.left, r.top, r.right, r.bottom


def no_activate(tk_window):
    """Fenster nimmt dem Spiel nie den Fokus weg."""
    tk_window.update_idletasks()
    hwnd = user32.GetParent(tk_window.winfo_id()) or tk_window.winfo_id()
    style = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, style | 0x08000000 | 0x00000080 | 0x00000008)


def parse_hotkey(text):
    parts = [p.strip().lower() for p in text.split("+")]
    key = parts[-1].upper()
    if key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x6F + int(key[1:])
    elif len(key) == 1 and key.isalnum() and key.isascii():
        vk = ord(key)
    else:
        raise ValueError(f"Unbekannte Taste im Hotkey: {text}")
    mods = 0
    for p in parts[:-1]:
        if p not in MOD:
            raise ValueError(f"Unbekannte Zusatztaste im Hotkey: {text}")
        mods |= MOD[p]
    return mods, vk


# ------------------------------------------------------------ Zwischenablage

def _open_clipboard():
    for _ in range(20):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.01)
    return False


def clipboard_text():
    if not _open_clipboard():
        return None
    try:
        h = user32.GetClipboardData(13)
        p = kernel32.GlobalLock(h) if h else None
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text):
    raw = text.encode("utf-16-le") + b"\0\0"
    if not _open_clipboard():
        return
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(2, len(raw))
        ctypes.memmove(kernel32.GlobalLock(h), raw, len(raw))
        kernel32.GlobalUnlock(h)
        user32.SetClipboardData(13, h)
    finally:
        user32.CloseClipboard()


def _key(vk, up=False):
    inp = INPUT(type=1)
    inp.u.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), 2 if up else 0, 0, 0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def copy_item():
    """Strg+Alt+C an das Spiel schicken und den Item-Text zurückgeben (None: kein Item)."""
    before = clipboard_text()
    seq = user32.GetClipboardSequenceNumber()
    pressed = []
    if is_down(VK["shift"]):
        _key(VK["shift"], True)
    for name in ("ctrl", "alt"):
        if not is_down(VK[name]):
            _key(VK[name])
            pressed.append(VK[name])
    _key(0x43)
    time.sleep(0.03)
    _key(0x43, True)
    for vk in reversed(pressed):
        _key(vk, True)
    end = time.time() + 0.6
    while time.time() < end and user32.GetClipboardSequenceNumber() == seq:
        time.sleep(0.01)
    if user32.GetClipboardSequenceNumber() == seq:
        return None
    time.sleep(0.02)
    text = clipboard_text()
    if before is not None:  # alten Text wiederherstellen
        set_clipboard_text(before)
    return text


# ------------------------------------------------------------ Hotkey

class HotkeyThread(threading.Thread):
    """Der Hotkey ist nur aktiv, solange das Spiel im Vordergrund ist."""

    def __init__(self, hotkey, search_hotkey, title, on_check, on_search, on_escape, on_problem):
        super().__init__(daemon=True)
        self.keys = {HK_CHECK: hotkey, HK_SEARCH: search_hotkey}
        self.parsed = {i: parse_hotkey(k) for i, k in self.keys.items()}
        if self.parsed[HK_CHECK] == self.parsed[HK_SEARCH]:
            raise ValueError("hotkey und suche_hotkey müssen verschieden sein.")
        self.title = title
        self.on_check, self.on_search, self.on_escape = on_check, on_search, on_escape
        self.on_problem = on_problem
        self.overlay_open = False
        self.active, self.warned = set(), set()
        self.esc = False
        self.game = None

    def _sync(self):
        game = foreground_title() == self.title
        for i, (mods, vk) in self.parsed.items():
            if game and i not in self.active:
                if user32.RegisterHotKey(None, i, mods | 0x4000, vk):
                    self.active.add(i)
                elif i not in self.warned:
                    self.warned.add(i)
                    self.on_problem(self.keys[i])
            elif not game and i in self.active:
                user32.UnregisterHotKey(None, i)
                self.active.discard(i)
        want_esc = game and self.overlay_open
        if want_esc and not self.esc:
            self.esc = bool(user32.RegisterHotKey(None, HK_ESC, 0x4000, 0x1B))
        elif not want_esc and self.esc:
            user32.UnregisterHotKey(None, HK_ESC)
            self.esc = False

    def run(self):
        user32.SetTimer(None, 0, 100, None)
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_TIMER:
                self._sync()
            elif msg.message == WM_HOTKEY and msg.wParam == HK_ESC:
                self.on_escape()
            elif msg.message == WM_HOTKEY and foreground_title() == self.title:
                self.game = user32.GetForegroundWindow()
                if msg.wParam == HK_SEARCH:
                    self.on_search()
                else:
                    self.on_check(copy_item())

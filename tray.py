"""Symbol im Infobereich (Tray) mit Menü, nur über die Windows-API."""
import ctypes
import logging
import threading
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CLASS = "PoE2PreischeckTray"
WM_DESTROY, WM_CLOSE, WM_COMMAND, WM_NULL = 0x0002, 0x0010, 0x0111, 0
WM_LBUTTONUP, WM_RBUTTONUP = 0x0202, 0x0205
WM_TRAY, WM_SHOW = 0x8001, 0x8002
NIM_ADD, NIM_DELETE = 0, 2

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("proc", WNDPROC), ("cls", ctypes.c_int), ("wnd", ctypes.c_int),
                ("inst", w.HINSTANCE), ("icon", w.HANDLE), ("cursor", w.HANDLE), ("brush", w.HANDLE),
                ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]


class NOTIFYICONDATA(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT), ("msg", w.UINT),
                ("hIcon", w.HANDLE), ("tip", w.WCHAR * 128), ("state", w.DWORD), ("mask", w.DWORD),
                ("info", w.WCHAR * 256), ("version", w.UINT), ("title", w.WCHAR * 64), ("infoFlags", w.DWORD),
                ("guid", ctypes.c_byte * 16), ("balloon", w.HANDLE)]


user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASS)]
user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
user32.CreateWindowExW.restype = w.HWND
user32.DestroyWindow.argtypes = [w.HWND]
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
user32.FindWindowW.restype = w.HWND
user32.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]
user32.LoadImageW.restype = w.HANDLE
user32.CreatePopupMenu.restype = w.HMENU
user32.AppendMenuW.argtypes = [w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR]
user32.TrackPopupMenu.argtypes = [w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.LPVOID]
user32.DestroyMenu.argtypes = [w.HMENU]
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.AllowSetForegroundWindow.argtypes = [w.DWORD]
shell32.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(NOTIFYICONDATA)]
kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
kernel32.GetModuleHandleW.restype = w.HMODULE


def show_running():
    """Die schon laufende Instanz ihr Fenster zeigen lassen. False, wenn keine gefunden wurde."""
    hwnd = user32.FindWindowW(CLASS, None)
    if not hwnd:
        return False
    user32.AllowSetForegroundWindow(0xFFFFFFFF)
    return bool(user32.PostMessageW(hwnd, WM_SHOW, 0, 0))


class Tray(threading.Thread):
    """menu: [(Text, Funktion)]. Der erste Eintrag gilt auch für den Linksklick."""

    def __init__(self, icon, tip, menu):
        super().__init__(daemon=True)
        self.icon_path, self.tip, self.menu = str(icon), tip, menu
        self.hwnd = None
        self.visible = False     # nur dann darf das Fenster aus der Taskleiste verschwinden

    def _add(self):
        self.visible = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.data)))

    def _popup(self):
        menu = user32.CreatePopupMenu()
        for i, (text, _) in enumerate(self.menu, 1):
            user32.AppendMenuW(menu, 0, i, text)
        p = w.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        user32.SetForegroundWindow(self.hwnd)  # sonst schließt das Menü nicht beim Klick daneben
        user32.TrackPopupMenu(menu, 0, p.x, p.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)

    def _proc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_TRAY and lp == WM_LBUTTONUP or msg == WM_SHOW:
                self.menu[0][1]()
            elif msg == WM_TRAY and lp == WM_RBUTTONUP:
                self._popup()
            elif msg == WM_COMMAND and 1 <= (wp & 0xFFFF) <= len(self.menu):
                self.menu[(wp & 0xFFFF) - 1][1]()
            elif msg == self.taskbar_created:  # Explorer wurde neu gestartet
                self._add()
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
            elif msg == WM_DESTROY:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.data))
                self.visible = False
                user32.PostQuitMessage(0)
            else:
                return user32.DefWindowProcW(hwnd, msg, wp, lp)
        except Exception:
            logging.exception("Tray")
        return 0

    def run(self):
        inst = kernel32.GetModuleHandleW(None)
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.proc = WNDPROC(self._proc)  # Referenz halten, sonst räumt Python sie weg
        self.data = NOTIFYICONDATA()
        user32.RegisterClassW(ctypes.byref(WNDCLASS(proc=self.proc, inst=inst, name=CLASS)))
        self.hwnd = user32.CreateWindowExW(0, CLASS, "", 0, 0, 0, 0, 0, None, None, inst, None)
        icon = user32.LoadImageW(None, self.icon_path, 1, user32.GetSystemMetrics(49), user32.GetSystemMetrics(50), 0x10)
        d = self.data
        d.cbSize, d.hWnd, d.uID, d.uFlags, d.msg = ctypes.sizeof(d), self.hwnd, 1, 1 | 2 | 4, WM_TRAY
        d.hIcon, d.tip = icon, self.tip
        self._add()
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def stop(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
            self.join(1)

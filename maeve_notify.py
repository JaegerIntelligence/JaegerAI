"""Windows notifications for Maeve: a toast when a long job finishes while her window is out of sight.

Uses the shell's own notification-area API (Shell_NotifyIcon), so no package or download. The icon sits in the
notification area only while a toast is showing; clicking the toast brings Maeve's window back. Native callbacks
only queue the click (never touch Tk from them); the Tk side picks it up with `after`.
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from collections import deque
import ctypes
from ctypes import wintypes
import sys

WM_USER = 0x0400
CALLBACK_MESSAGE = WM_USER + 77
NIN_SELECT = WM_USER
NIN_BALLOONHIDE = WM_USER + 3
NIN_BALLOONTIMEOUT = WM_USER + 4
NIN_BALLOONUSERCLICK = WM_USER + 5
WM_LBUTTONUP = 0x0202
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO, NIF_SHOWTIP = 0x1, 0x2, 0x4, 0x10, 0x80
NIIF_INFO, NIIF_USER, NIIF_LARGE_ICON = 0x1, 0x4, 0x20
NOTIFYICON_VERSION_4 = 4
HWND_MESSAGE = -3
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
FLASHW_ALL, FLASHW_TIMERNOFG = 0x3, 0xC
GA_ROOT = 2
POLL_MS = 250
ICON_LIFETIME_MS = 60_000


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]


class FLASHWINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]


LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


def _api():
    user = ctypes.WinDLL("user32", use_last_error=True)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user.DefWindowProcW.restype = LRESULT
    user.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user.RegisterClassW.restype = wintypes.ATOM
    user.RegisterClassW.argtypes = (ctypes.POINTER(WNDCLASSW),)
    user.CreateWindowExW.restype = wintypes.HWND
    user.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                     wintypes.HINSTANCE, wintypes.LPVOID)
    user.DestroyWindow.argtypes = (wintypes.HWND,)
    user.LoadImageW.restype = wintypes.HANDLE
    user.LoadImageW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                wintypes.UINT)
    user.DestroyIcon.argtypes = (wintypes.HICON,)
    user.FlashWindowEx.argtypes = (ctypes.POINTER(FLASHWINFO),)
    user.GetAncestor.restype = wintypes.HWND
    user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    user.GetForegroundWindow.restype = wintypes.HWND
    shell.Shell_NotifyIconW.restype = wintypes.BOOL
    shell.Shell_NotifyIconW.argtypes = (wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    kernel.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
    return user, shell, kernel


def set_app_name(name="Maeve"):
    """Name Maeve's windows and notifications "Maeve" instead of "Python". Call before the first window opens."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(name)
        except (AttributeError, OSError):
            pass


def window_handle(root):
    """The top-level Windows handle of a Tk window."""
    if sys.platform != "win32":
        return None
    user, _, _ = _api()
    return user.GetAncestor(root.winfo_id(), GA_ROOT)


def out_of_sight(root):
    """True when the window is minimized or another app is in front, so a finished job needs a notification."""
    try:
        if root.state() == "iconic" or root.state() == "withdrawn":
            return True
        if sys.platform != "win32":
            return root.focus_get() is None
        user, _, _ = _api()
        foreground = user.GetForegroundWindow()
        return not foreground or user.GetAncestor(foreground, GA_ROOT) != window_handle(root)
    except Exception:  # noqa: BLE001 - a missed check only means no notification
        return False


def flash(root):
    """Flash the taskbar button until the window is brought forward."""
    if sys.platform != "win32":
        return
    user, _, _ = _api()
    info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), window_handle(root), FLASHW_ALL | FLASHW_TIMERNOFG, 0, 0)
    user.FlashWindowEx(ctypes.byref(info))


class Notifier:
    """Show a Windows toast for Maeve; on_click runs on the Tk thread when the user clicks it."""

    _class_name = "MaeveNotifier"
    _registered = False

    def __init__(self, root, icon_path, on_click):
        self.root = root
        self.on_click = on_click
        self.hwnd = None
        self.showing = False
        self.events = deque()
        self.expire = None
        if sys.platform != "win32":
            return
        self.user, self.shell, kernel = _api()
        self._procedure = WNDPROC(self._window_proc)  # kept alive for as long as the window exists
        instance = kernel.GetModuleHandleW(None)
        window_class = WNDCLASSW(lpfnWndProc=self._procedure, hInstance=instance,
                                 lpszClassName=f"{self._class_name}{id(self)}")
        if not self.user.RegisterClassW(ctypes.byref(window_class)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = self.user.CreateWindowExW(0, window_class.lpszClassName, "Maeve", 0, 0, 0, 0, 0,
                                              HWND_MESSAGE, None, instance, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.icon = self.user.LoadImageW(None, str(icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE) if icon_path else None
        self.large_icon = self.user.LoadImageW(None, str(icon_path), IMAGE_ICON, 64, 64, LR_LOADFROMFILE) \
            if icon_path else None
        self.root.after(POLL_MS, self._poll)

    def _window_proc(self, hwnd, message, wparam, lparam):
        # Runs inside Windows' message dispatch: only record what happened.
        if message == CALLBACK_MESSAGE:
            self.events.append(lparam & 0xFFFF)
            return 0
        return self.user.DefWindowProcW(hwnd, message, wparam, lparam)

    def _data(self):
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = self.hwnd
        data.uID = 1
        return data

    def notify(self, title, message):
        if not self.hwnd:
            return False
        data = self._data()
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_INFO | NIF_SHOWTIP
        data.uCallbackMessage = CALLBACK_MESSAGE
        data.hIcon = self.icon
        data.szTip = "Maeve"
        data.szInfoTitle = title[:63]
        data.szInfo = message[:255]
        data.dwInfoFlags = (NIIF_USER | NIIF_LARGE_ICON) if self.large_icon else NIIF_INFO
        data.hBalloonIcon = self.large_icon
        if self.showing:
            shown = self.shell.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data))
        else:
            shown = self.shell.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data))
            if shown:
                data.uVersion = NOTIFYICON_VERSION_4
                self.shell.Shell_NotifyIconW(NIM_SETVERSION, ctypes.byref(data))
        self.showing = bool(shown) or self.showing
        if self.expire is not None:
            self.root.after_cancel(self.expire)
        self.expire = self.root.after(ICON_LIFETIME_MS, self.remove)
        return bool(shown)

    def remove(self):
        self.expire = None
        if self.showing and self.hwnd:
            self.shell.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._data()))
        self.showing = False

    def _poll(self):
        try:
            while self.events:
                event = self.events.popleft()
                if event in (NIN_BALLOONUSERCLICK, NIN_SELECT, WM_LBUTTONUP):
                    self.remove()
                    self.on_click()
            self.root.after(POLL_MS, self._poll)
        except Exception:  # noqa: BLE001 - the window is closing
            pass

    def close(self):
        self.remove()
        if self.hwnd:
            self.user.DestroyWindow(self.hwnd)
            self.hwnd = None
        for icon in (getattr(self, "icon", None), getattr(self, "large_icon", None)):
            if icon:
                self.user.DestroyIcon(icon)
        self.icon = self.large_icon = None

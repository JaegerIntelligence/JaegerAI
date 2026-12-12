"""Maeve's icon in the Windows notification area (system tray).

It shows whether Maeve is running and, when she is, what she's doing: a dim, empty diamond while she's off, a steady
rose core while she's ready, and a pulsing core while she works (pink: thinking or writing, gold: drawing,
lilac: videos and 3D; a slow, softer pulse for background work like album covers). Hover for a tooltip, left-click to
open Maeve, right-click for her status and Open / Close / Start with Windows / Hide.

Her apps write what they're doing to data/activity (maeve_activity.py); this reads it once a second. It runs in its
own small process (pythonw, Win32 through ctypes, no packages), started by Maeve, the Hub and the phone server, and,
unless switched off in its menu, at Windows sign-in.

    pythonw maeve_tray.py            run the icon (only one copy ever runs)
    python  maeve_tray.py --status   print what the icon would show (works anywhere, for testing)
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import maeve_activity as activity

ROOT = Path(__file__).resolve().parent
ICONS = ROOT / "assets/icons/tray"
SETTINGS = ROOT / "data/tray.json"
MUTEX = "Local\\MaeveTrayIcon"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "Maeve tray icon"
FRAMES = 12
POLL_MS = 1000
FRAME_MS = 110
BACKGROUND_FRAME_MS = 220


# ----- what to show (plain Python, testable anywhere) -----

def app_names(apps):
    names = []
    for app in sorted(apps, key=lambda a: ("chat", "hub", "phone").index(a["app"]) if a.get("app") in
                      ("chat", "hub", "phone") else 9):
        name = activity.APPS.get(app.get("app"), app.get("app"))
        if name and name not in names and app.get("app") != "tray":
            names.append(name)
    return names


def view(apps, jobs, now=None):
    """Everything the icon shows: (state, background, tooltip, status lines for the menu)."""
    names = app_names(apps)
    picked = activity.current_jobs(jobs)
    if not names and not picked:
        return "off", False, "Maeve isn't running", ["Maeve isn't running"]
    lines = [describe for describe in (activity.describe(job, now) for job in picked)]
    group, background = activity.colour(jobs)
    state = group or "idle"
    open_line = "Open: " + ", ".join(names) if names else "No Maeve window is open"
    if lines:
        head = "Maeve: " + lines[0]
        more = f"\n+ {len(lines) - 1} more" if len(lines) > 1 else ""
        tip = head[:100] + more
    else:
        tip = "Maeve is ready, nothing running"
    tip = (tip + "\n" + open_line)[:127] if names else tip[:127]
    status = (["Maeve is working on:"] + ["   " + line for line in lines] if lines
              else ["Maeve is ready, nothing running"]) + [open_line]
    return state, background, tip, status


def load_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(settings):
    try:
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    except OSError:
        pass


def pythonw():
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return candidate if candidate.is_file() else exe


def tray_command():
    return f'"{pythonw()}" -X utf8 -B "{ROOT / "maeve_tray.py"}"'


def start_with_windows():
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, RUN_VALUE)[0])
    except OSError:
        return False


def set_start_with_windows(on):
    if sys.platform != "win32":
        return
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, tray_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except OSError:
                pass
    settings = load_settings()
    settings["start_with_windows"] = bool(on)
    save_settings(settings)


def running():
    """True when the tray icon is already up (its single-instance mutex exists)."""
    if sys.platform != "win32":
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.restype = ctypes.c_void_p
    kernel.OpenMutexW.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p)
    handle = kernel.OpenMutexW(0x00100000, False, MUTEX)  # SYNCHRONIZE
    if handle:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return True
    return False


def ensure_running():
    """Start the tray icon if it isn't up. Safe to call from any of Maeve's apps; never raises."""
    if sys.platform != "win32" or os.environ.get("MAEVE_NO_TRAY"):
        return False
    try:
        if running():
            return False
        flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW
        subprocess.Popen([str(pythonw()), "-X", "utf8", "-B", str(ROOT / "maeve_tray.py")], cwd=str(ROOT),
                         creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:  # noqa: BLE001 - the icon is a nicety; Maeve runs without it
        return False


# ----- the Win32 icon -----

def run_icon():
    from ctypes import wintypes

    user = ctypes.WinDLL("user32", use_last_error=True)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                    ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                    ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                    ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT),
                    ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                    ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]

    class MSG(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                    ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", wintypes.POINT),
                    ("lPrivate", wintypes.DWORD)]

    user.DefWindowProcW.restype = LRESULT
    user.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user.RegisterClassW.restype = wintypes.ATOM
    user.RegisterClassW.argtypes = (ctypes.POINTER(WNDCLASSW),)
    user.CreateWindowExW.restype = wintypes.HWND
    user.CreateWindowExW.argtypes = (wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                     wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID)
    user.LoadImageW.restype = wintypes.HANDLE
    user.LoadImageW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                wintypes.UINT)
    user.DestroyIcon.argtypes = (wintypes.HICON,)
    user.SetTimer.restype = ctypes.c_size_t
    user.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
    user.KillTimer.argtypes = (wintypes.HWND, ctypes.c_size_t)
    user.GetMessageW.argtypes = (ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
    user.TranslateMessage.argtypes = (ctypes.POINTER(MSG),)
    user.DispatchMessageW.restype = LRESULT
    user.DispatchMessageW.argtypes = (ctypes.POINTER(MSG),)
    user.PostQuitMessage.argtypes = (ctypes.c_int,)
    user.RegisterWindowMessageW.restype = wintypes.UINT
    user.RegisterWindowMessageW.argtypes = (wintypes.LPCWSTR,)
    user.CreatePopupMenu.restype = wintypes.HMENU
    user.AppendMenuW.argtypes = (wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR)
    user.SetMenuDefaultItem.argtypes = (wintypes.HMENU, wintypes.UINT, wintypes.UINT)
    user.TrackPopupMenu.restype = wintypes.UINT  # with TPM_RETURNCMD: the chosen item's id
    user.TrackPopupMenu.argtypes = (wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    wintypes.HWND, ctypes.c_void_p)
    user.DestroyMenu.argtypes = (wintypes.HMENU,)
    user.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    user.SetForegroundWindow.argtypes = (wintypes.HWND,)
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user.EnumWindows.argtypes = (ENUMPROC, wintypes.LPARAM)
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    user.IsIconic.argtypes = (wintypes.HWND,)
    user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user.GetWindow.restype = wintypes.HWND
    user.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
    user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.MessageBoxW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
    user.GetSystemMetrics.argtypes = (ctypes.c_int,)
    shell.Shell_NotifyIconW.restype = wintypes.BOOL
    shell.Shell_NotifyIconW.argtypes = (wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
    kernel.GetModuleHandleW.restype = wintypes.HMODULE
    kernel.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)

    WM_DESTROY, WM_CLOSE, WM_TIMER, WM_COMMAND = 0x0002, 0x0010, 0x0113, 0x0111
    WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0202, 0x0205, 0x007B
    WM_APP = 0x8000
    CALLBACK = WM_APP + 21
    NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
    NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
    IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
    MF_STRING, MF_GRAYED, MF_SEPARATOR, MF_CHECKED = 0x0, 0x1, 0x800, 0x8
    TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80
    SW_RESTORE, SW_SHOW = 9, 5
    MB_YESNO, MB_ICONQUESTION, IDYES = 0x4, 0x20, 6
    POLL_TIMER, FRAME_TIMER = 1, 2
    ITEM_OPEN, ITEM_HUB, ITEM_CLOSE, ITEM_STARTUP, ITEM_HIDE = 101, 102, 103, 104, 105

    mutex = kernel.CreateMutexW(None, False, MUTEX)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: another copy is up
        return 0
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2: crisp icon
    except (AttributeError, OSError):
        pass
    try:
        shell.SetCurrentProcessExplicitAppUserModelID("Maeve.Tray")
    except (AttributeError, OSError):
        pass
    activity.register_app("tray")

    settings = load_settings()
    if "start_with_windows" not in settings:  # first run: on by default, so the icon is there even when Maeve isn't
        try:
            set_start_with_windows(True)
        except OSError:
            pass
    elif settings.get("start_with_windows"):
        try:
            set_start_with_windows(True)  # keeps the command right if Maeve's folder or Python moved
        except OSError:
            pass

    side = user.GetSystemMetrics(49) or 16  # SM_CXSMICON, already scaled for the display

    def load(name):
        path = ICONS / f"{name}.ico"
        handle = user.LoadImageW(None, str(path), IMAGE_ICON, side, side, LR_LOADFROMFILE) if path.is_file() else None
        if not handle:  # icons missing: fall back to Maeve's app icon
            handle = user.LoadImageW(None, str(ROOT / "assets/maeve.ico"), IMAGE_ICON, side, side, LR_LOADFROMFILE)
        return handle

    icons = {"off": [load("off")], "idle": [load("idle")]}
    for group in ("think", "draw", "animate"):
        icons[group] = [load(f"{group}-{n:02d}") for n in range(FRAMES)]

    state = {"view": ("off", False, "Maeve", []), "frame": 0, "animating": None, "added": False,
             "apps": [], "jobs": []}
    taskbar_created = user.RegisterWindowMessageW("TaskbarCreated")

    def data():
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        return nid

    def show(add=False):
        kind, _, tip, _ = state["view"]
        frames = icons.get(kind) or icons["idle"]
        nid = data()
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = CALLBACK
        nid.hIcon = frames[state["frame"] % len(frames)]
        nid.szTip = tip[:127]
        if add or not state["added"]:
            state["added"] = bool(shell.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))) or \
                bool(shell.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))
        else:
            if not shell.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)):
                state["added"] = bool(shell.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))

    def refresh():
        apps, jobs = activity.snapshot()
        state["apps"], state["jobs"] = apps, jobs
        new = view(apps, jobs)
        old = state["view"]
        state["view"] = new
        kind, background = new[0], new[1]
        animate = kind in ("think", "draw", "animate")
        speed = BACKGROUND_FRAME_MS if background else FRAME_MS
        if animate and state["animating"] != speed:
            user.SetTimer(hwnd, FRAME_TIMER, speed, None)
            state["animating"] = speed
        elif not animate and state["animating"]:
            user.KillTimer(hwnd, FRAME_TIMER)
            state["animating"] = None
            state["frame"] = 0
        if new[0] != old[0] or new[2] != old[2] or not state["added"]:
            show()

    def windows_of(app):
        """Visible top-level Tk windows of one of Maeve's apps, main window first."""
        pids = {a["pid"] for a in state["apps"] if a.get("app") == app}
        found = []

        def each(handle, _):
            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
            if pid.value in pids and not user.GetWindow(handle, 4):  # GW_OWNER: skip dialogs
                cls = ctypes.create_unicode_buffer(64)
                user.GetClassNameW(handle, cls, 64)
                title = ctypes.create_unicode_buffer(256)
                user.GetWindowTextW(handle, title, 256)
                if cls.value == "TkTopLevel" and title.value and (user.IsWindowVisible(handle) or
                                                                  user.IsIconic(handle)):
                    found.append((not title.value.startswith("Maeve"), handle))
            return True

        user.EnumWindows(ENUMPROC(each), 0)
        return [handle for _, handle in sorted(found)]

    def bring_forward(handle):
        if user.IsIconic(handle):
            user.ShowWindow(handle, SW_RESTORE)
        else:
            user.ShowWindow(handle, SW_SHOW)
        user.SetForegroundWindow(handle)

    def launch(args):
        try:
            subprocess.Popen(args, cwd=str(ROOT), creationflags=0x08000000, close_fds=True)
        except OSError:
            pass

    def open_maeve():
        found = windows_of("chat")
        if found:
            bring_forward(found[0])
            return
        link = ROOT / "Maeve.lnk"
        if link.is_file():
            os.startfile(str(link))  # same as her desktop shortcut
        else:
            launch([str(pythonw()), "-X", "utf8", "-B", str(ROOT / "maeve.py"), "--gui"])

    def open_hub():
        found = windows_of("hub")
        if found:
            bring_forward(found[0])
        else:
            launch([str(pythonw()), "-X", "utf8", "-B", str(ROOT / "maeve_hub.py")])

    def close_maeve():
        found = windows_of("chat")
        if not found:
            return
        busy = [j for j in activity.current_jobs(state["jobs"])
                if j.get("where") in ("chat", "books", "tales", "studio", "music") and not j.get("background")]
        if busy:
            text = (f"Maeve is still busy: {activity.describe(busy[0]).lower()}.\n\n"
                    "Close her anyway? That job will stop.")
            if user.MessageBoxW(hwnd, text, "Maeve", MB_YESNO | MB_ICONQUESTION) != IDYES:
                return
        user.PostMessageW(found[0], WM_CLOSE, 0, 0)  # her own close, exactly like the window's X

    def menu():
        refresh()
        _, _, _, status = state["view"]
        names = app_names(state["apps"])
        popup = user.CreatePopupMenu()
        for line in status:
            user.AppendMenuW(popup, MF_STRING | MF_GRAYED, 0, line.replace("&", "&&"))
        user.AppendMenuW(popup, MF_SEPARATOR, 0, None)
        user.AppendMenuW(popup, MF_STRING, ITEM_OPEN, "Open Maeve")
        user.AppendMenuW(popup, MF_STRING, ITEM_HUB, "Open Maeve Hub")
        if "Maeve" in names:
            user.AppendMenuW(popup, MF_STRING, ITEM_CLOSE, "Close Maeve")
        user.AppendMenuW(popup, MF_SEPARATOR, 0, None)
        user.AppendMenuW(popup, MF_STRING | (MF_CHECKED if start_with_windows() else 0), ITEM_STARTUP,
                         "Show this icon when Windows starts")
        user.AppendMenuW(popup, MF_STRING, ITEM_HIDE, "Hide this icon (until Maeve next opens)")
        user.SetMenuDefaultItem(popup, ITEM_OPEN, False)
        point = wintypes.POINT()
        user.GetCursorPos(ctypes.byref(point))
        user.SetForegroundWindow(hwnd)  # so the menu closes when you click elsewhere
        chosen = user.TrackPopupMenu(popup, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, point.x, point.y, 0,
                                     hwnd, None)
        user.DestroyMenu(popup)
        user.PostMessageW(hwnd, 0, 0, 0)  # WM_NULL, per the TrackPopupMenu notes
        if chosen == ITEM_OPEN:
            open_maeve()
        elif chosen == ITEM_HUB:
            open_hub()
        elif chosen == ITEM_CLOSE:
            close_maeve()
        elif chosen == ITEM_STARTUP:
            try:
                set_start_with_windows(not start_with_windows())
            except OSError:
                pass
        elif chosen == ITEM_HIDE:
            user.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    def procedure(handle, message, wparam, lparam):
        try:
            if message == CALLBACK:
                event = lparam & 0xFFFF
                if event == WM_LBUTTONUP:
                    open_maeve()
                elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    menu()
                return 0
            if message == WM_TIMER:
                if wparam == POLL_TIMER:
                    refresh()
                elif wparam == FRAME_TIMER:
                    state["frame"] = (state["frame"] + 1) % FRAMES
                    show()
                return 0
            if message == taskbar_created:  # Explorer restarted: put the icon back
                state["added"] = False
                show(add=True)
                return 0
            if message == WM_CLOSE:
                user.DestroyWindow(handle)
                return 0
            if message == WM_DESTROY:
                shell.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data()))
                user.PostQuitMessage(0)
                return 0
        except Exception:  # noqa: BLE001 - never let one bad read take the icon down
            pass
        return user.DefWindowProcW(handle, message, wparam, lparam)

    user.DestroyWindow.argtypes = (wintypes.HWND,)
    keep = WNDPROC(procedure)
    instance = kernel.GetModuleHandleW(None)
    window_class = WNDCLASSW(lpfnWndProc=keep, hInstance=instance, lpszClassName="MaeveTrayIcon")
    if not user.RegisterClassW(ctypes.byref(window_class)):
        return 1
    hwnd = user.CreateWindowExW(0, "MaeveTrayIcon", "Maeve tray icon", 0, 0, 0, 0, 0, None, None, instance, None)
    if not hwnd:
        return 1
    refresh()
    show(add=True)
    user.SetTimer(hwnd, POLL_TIMER, POLL_MS, None)
    message = MSG()
    while user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        user.TranslateMessage(ctypes.byref(message))
        user.DispatchMessageW(ctypes.byref(message))
    for frames in icons.values():
        for icon in frames:
            if icon:
                user.DestroyIcon(icon)
    del keep, mutex
    return 0


def main():
    parser = argparse.ArgumentParser(description="Maeve's icon in the Windows notification area.")
    parser.add_argument("--status", action="store_true", help="Print what the icon would show, then exit.")
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.status or sys.platform != "win32":
        apps, jobs = activity.snapshot(tidy=False)
        state, background, tip, status = view(apps, jobs)
        print(f"icon: {state}{' (background pace)' if background else ''}")
        print("tooltip: " + tip.replace("\n", " | "))
        print("\n".join(status))
        return
    raise SystemExit(run_icon())


if __name__ == "__main__":
    main()

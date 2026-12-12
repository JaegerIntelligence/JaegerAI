"""Receive ordinary Windows Explorer file drops on a native Tk window."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from collections import deque
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
from tkinter import TclError


WM_DROPFILES = 0x0233
WM_NCDESTROY = 0x0082
GA_ROOT = 2
MAX_DROP_FILES = 16
MAX_PATH_CHARS = 32767
POLL_MS = 100


class _ShellDrop:
    def __init__(self):
        shell = ctypes.WinDLL("shell32.dll", winmode=0x800)
        controls = ctypes.WinDLL("comctl32.dll", winmode=0x800)
        windows = ctypes.WinDLL("user32.dll", winmode=0x800)
        hwnd, uint = wintypes.HWND, wintypes.UINT
        wparam, lparam = wintypes.WPARAM, wintypes.LPARAM
        result = ctypes.c_ssize_t
        subclass_id = ctypes.c_size_t
        self.procedure = ctypes.WINFUNCTYPE(result, hwnd, uint, wparam, lparam, subclass_id, subclass_id)

        self.ancestor = self.bind(windows.GetAncestor, hwnd, hwnd, uint)
        self.install = self.bind(controls.SetWindowSubclass, wintypes.BOOL, hwnd, self.procedure,
                                 subclass_id, subclass_id)
        self.remove = self.bind(controls.RemoveWindowSubclass, wintypes.BOOL, hwnd, self.procedure, subclass_id)
        self.forward = self.bind(controls.DefSubclassProc, result, hwnd, uint, wparam, lparam)
        self.accept = self.bind(shell.DragAcceptFiles, None, hwnd, wintypes.BOOL)
        self.query = self.bind(shell.DragQueryFileW, uint, wintypes.HANDLE, uint, wintypes.LPWSTR, uint)
        self.finish = self.bind(shell.DragFinish, None, wintypes.HANDLE)

    @staticmethod
    def bind(function, result, *arguments):
        function.restype = result
        function.argtypes = arguments
        return function

    def paths(self, handle):
        count = min(self.query(handle, 0xFFFFFFFF, None, 0), MAX_DROP_FILES)
        paths = []
        for index in range(count):
            length = self.query(handle, index, None, 0)
            if 0 < length <= MAX_PATH_CHARS:
                buffer = ctypes.create_unicode_buffer(length + 1)
                if self.query(handle, index, buffer, len(buffer)) == length:
                    paths.append(Path(buffer.value))
        return tuple(paths)


class WindowsFileDrop:
    """Deliver the first 16 paths in each file drop from a Tk idle callback.

    Create and close this on the Tk thread. The handler owns file validation.
    `available` becomes true once the native window has been registered.
    """

    def __init__(self, root, callback):
        self._root = root
        self._callback = callback
        self._hwnd = None
        self._shell = None
        self._closed = False
        self._bindings = {}
        self._pending = deque()
        self._delivery = None
        if sys.platform != "win32":
            return

        try:
            self._shell = _ShellDrop()
            self._procedure = self._shell.procedure(self._window_proc)
            self._bindings["<Map>"] = root.bind("<Map>", self._map, add="+")
            self._bindings["<Destroy>"] = root.bind("<Destroy>", self._destroy, add="+")
            if root.winfo_ismapped():
                self._attach()
            self._delivery = root.after(POLL_MS, self._poll)
        except (OSError, AttributeError, TclError):
            self.close()

    @property
    def available(self):
        return self._hwnd is not None

    def _map(self, event):
        if event.widget is self._root and not self._closed:
            self._attach()

    def _attach(self):
        hwnd = self._shell.ancestor(self._root.winfo_id(), GA_ROOT)
        if not hwnd or hwnd == self._hwnd:
            return
        self._detach()
        if self._shell.install(hwnd, self._procedure, 0, 0):
            self._hwnd = hwnd
            self._shell.accept(hwnd, True)

    def _detach(self):
        if self._hwnd is not None:
            hwnd, self._hwnd = self._hwnd, None
            self._shell.accept(hwnd, False)
            self._shell.remove(hwnd, self._procedure, 0)

    def _destroy(self, event):
        if event.widget is self._root:
            self.close()

    def _window_proc(self, hwnd, message, wparam, lparam, _subclass_id, _data):
        if message == WM_DROPFILES:
            if wparam:
                try:
                    paths = self._shell.paths(wparam)
                except (OSError, ValueError, OverflowError):
                    paths = ()
                finally:
                    self._shell.finish(wparam)
                if paths and not self._closed:
                    # Only queue here. Calling Tk from inside this native window procedure aborts Python
                    # ("PyEval_RestoreThread ... GIL is released"), so _poll hands the drop to Tk instead.
                    self._pending.append(paths)
            return 0
        if message == WM_NCDESTROY and hwnd == self._hwnd:
            self._detach()
        return self._shell.forward(hwnd, message, wparam, lparam)

    def _poll(self):
        self._delivery = None
        if self._closed:
            return
        try:
            while self._pending:
                self._callback(self._pending.popleft())
        finally:
            if not self._closed:
                try:
                    self._delivery = self._root.after(POLL_MS, self._poll)
                except TclError:
                    pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._detach()
        self._pending.clear()
        if self._delivery is not None:
            try:
                self._root.after_cancel(self._delivery)
            except TclError:
                pass
            self._delivery = None
        for sequence, binding in self._bindings.items():
            try:
                self._root.unbind(sequence, binding)
            except TclError:
                pass
        self._bindings.clear()

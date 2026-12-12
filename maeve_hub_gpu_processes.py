"""Read per-process GPU utilization from Windows' WDDM performance counters."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import ctypes
from ctypes import wintypes
from math import isfinite
import os
import re


_PATH = r"\GPU Engine(*)\Utilization Percentage"
_PROCESS_ID = re.compile(r"^pid_(\d+)_", re.ASCII | re.IGNORECASE)
_PDH_FMT_DOUBLE = 0x200
_PDH_MORE_DATA = 0x800007D2
_VALID_STATUS = (0, 1)
_MAX_BUFFER_BYTES = 16 * 1024 * 1024


class _CounterData(ctypes.Union):
    _fields_ = [("number", ctypes.c_double), ("large", ctypes.c_longlong), ("string", wintypes.LPWSTR)]


class _CounterValue(ctypes.Structure):
    _fields_ = [("status", wintypes.DWORD), ("data", _CounterData)]


class _CounterItem(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("value", _CounterValue)]


class GpuProcessSampler:
    """Report each PID's busiest engine across adapters, like Windows Task Manager."""

    def __init__(self):
        self._pdh = None
        self._query = wintypes.HANDLE()
        self._counter = wintypes.HANDLE()
        self._primed = False
        if os.name != "nt":
            return
        try:
            pdh = ctypes.WinDLL("pdh", winmode=0x800)
        except OSError:
            return
        for name, arguments in (
            ("PdhOpenQueryW", [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wintypes.HANDLE)]),
            ("PdhAddEnglishCounterW", [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_size_t,
                                      ctypes.POINTER(wintypes.HANDLE)]),
            ("PdhCollectQueryData", [wintypes.HANDLE]),
            ("PdhGetFormattedCounterArrayW", [
                wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
            ]),
            ("PdhCloseQuery", [wintypes.HANDLE]),
        ):
            function = getattr(pdh, name)
            function.argtypes = arguments
            function.restype = wintypes.DWORD
        self._pdh = pdh
        if (pdh.PdhOpenQueryW(None, 0, ctypes.byref(self._query)) or
                pdh.PdhAddEnglishCounterW(self._query, _PATH, 0, ctypes.byref(self._counter))):
            self.close()

    def close(self):
        if self._query.value:
            self._pdh.PdhCloseQuery(self._query)
            self._query = wintypes.HANDLE()
            self._counter = wintypes.HANDLE()
            self._primed = False

    def sample(self):
        if not self._query.value:
            return None
        if self._pdh.PdhCollectQueryData(self._query):
            self._primed = False
            return None
        if not self._primed:
            self._primed = True
            return None
        size, count = wintypes.DWORD(), wintypes.DWORD()
        get_array = self._pdh.PdhGetFormattedCounterArrayW
        args = (self._counter, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count))
        # Windows can add a GPU engine instance between the sizing and read calls.
        for _ in range(3):
            size.value = 0
            status = get_array(*args, None)
            if status != _PDH_MORE_DATA or not 0 < size.value <= _MAX_BUFFER_BYTES:
                return {} if status == 0 and count.value == 0 else None
            buffer = ctypes.create_string_buffer(size.value)
            status = get_array(*args, buffer)
            if status == 0:
                return _busiest_engines(buffer, count.value) or (None if count.value else {})
            if status != _PDH_MORE_DATA:
                break
        return None


def _busiest_engines(buffer, count):
    utilization = {}
    for item in ctypes.cast(buffer, ctypes.POINTER(_CounterItem * count)).contents:
        match = _PROCESS_ID.match(item.name or "")
        value = item.value.data.number
        if not match or item.value.status not in _VALID_STATUS or not isfinite(value) or value < 0:
            continue
        pid = int(match[1])
        if pid:
            utilization[pid] = max(utilization.get(pid, 0.0), min(100.0, value))
    return utilization

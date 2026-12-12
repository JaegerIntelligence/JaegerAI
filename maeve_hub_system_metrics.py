"""Read live Windows resource usage for the standalone Maeve Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import math
import os
from pathlib import Path
import shutil
import time


_PDH_FMT_DOUBLE_NO_CAP = 0x200 | 0x8000
_TH32CS_SNAPPROCESS = 0x2
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ALL_PROCESSOR_GROUPS = 0xFFFF


@dataclass(frozen=True)
class ProcessMetrics:
    pid: int
    name: str
    cpu_percent: float | None
    ram_bytes: int | None
    io_bytes_per_sec: float | None


@dataclass(frozen=True)
class SystemMetrics:
    cpu_percent: float | None = None
    ram_bytes_used: int | None = None
    ram_bytes_total: int | None = None
    disk_percent: float | None = None
    disk_bytes_used: int | None = None
    disk_bytes_total: int | None = None
    disk_read_bytes_per_sec: float | None = None
    disk_write_bytes_per_sec: float | None = None
    processes: tuple[ProcessMetrics, ...] = ()
    processes_available: bool = False


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD), ("memory_load", wintypes.DWORD),
        ("total_phys", ctypes.c_ulonglong), ("available_phys", ctypes.c_ulonglong),
        ("total_page_file", ctypes.c_ulonglong), ("available_page_file", ctypes.c_ulonglong),
        ("total_virtual", ctypes.c_ulonglong), ("available_virtual", ctypes.c_ulonglong),
        ("available_extended_virtual", ctypes.c_ulonglong),
    ]


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
        ("default_heap_id", ctypes.c_size_t), ("module_id", wintypes.DWORD),
        ("threads", wintypes.DWORD), ("parent_pid", wintypes.DWORD),
        ("base_priority", wintypes.LONG), ("flags", wintypes.DWORD), ("name", wintypes.WCHAR * 260),
    ]


class _ProcessMemory(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("page_fault_count", wintypes.DWORD),
        ("peak_working_set", ctypes.c_size_t), ("working_set", ctypes.c_size_t),
        ("peak_paged_pool", ctypes.c_size_t), ("paged_pool", ctypes.c_size_t),
        ("peak_nonpaged_pool", ctypes.c_size_t), ("nonpaged_pool", ctypes.c_size_t),
        ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t),
    ]


class _ProcessIO(ctypes.Structure):
    _fields_ = [(field, ctypes.c_ulonglong) for field in (
        "read_operations", "write_operations", "other_operations",
        "read_bytes", "write_bytes", "other_bytes",
    )]


class _CounterValue(ctypes.Structure):
    # The native field is a union. Double and the other members share a slot.
    _fields_ = [("status", wintypes.DWORD), ("value", ctypes.c_double)]


def _bind(dll, name, result, *args):
    native = getattr(dll, name)
    native.argtypes = args
    native.restype = result
    return native


def _ticks(value):
    return (value.dwHighDateTime << 32) | value.dwLowDateTime


def _cpu_percent(busy, total):
    return min(100.0, max(0.0, 100.0 * busy / total)) if total > 0 else None


class _DiskCounters:
    def __init__(self):
        pdh = ctypes.WinDLL("pdh.dll")
        handle, dword = wintypes.HANDLE, wintypes.DWORD
        open_query = _bind(pdh, "PdhOpenQueryW", wintypes.LONG, wintypes.LPCWSTR,
                           ctypes.c_size_t, ctypes.POINTER(handle))
        add_counter = _bind(pdh, "PdhAddEnglishCounterW", wintypes.LONG, handle, wintypes.LPCWSTR,
                            ctypes.c_size_t, ctypes.POINTER(handle))
        self._collect = _bind(pdh, "PdhCollectQueryData", wintypes.LONG, handle)
        self._read = _bind(pdh, "PdhGetFormattedCounterValue", wintypes.LONG, handle, dword,
                           ctypes.POINTER(dword), ctypes.POINTER(_CounterValue))
        self._close = _bind(pdh, "PdhCloseQuery", wintypes.LONG, handle)
        self._query = handle()
        self._counters = []
        if open_query(None, 0, ctypes.byref(self._query)) == 0:
            for counter in ("% Idle Time", "Disk Read Bytes/sec", "Disk Write Bytes/sec"):
                result = handle()
                path = "\\PhysicalDisk(_Total)\\" + counter
                status = add_counter(self._query, path, 0, ctypes.byref(result))
                self._counters.append(result if status == 0 else None)
            if not any(self._counters):
                self.close()

    def _value(self, handle):
        if not handle:
            return None
        counter = _CounterValue()
        if self._read(handle, _PDH_FMT_DOUBLE_NO_CAP, None, ctypes.byref(counter)) != 0 or counter.status not in (0, 1):
            return None
        value = counter.value
        return value if math.isfinite(value) and value >= 0 else None

    def sample(self):
        if not self._query or self._collect(self._query) != 0:
            return None, None, None
        idle, read, write = (self._value(counter) for counter in self._counters)
        return (max(0.0, 100.0 - idle) if idle is not None else None), read, write

    def close(self):
        if self._query:
            self._close(self._query)
            self._query = wintypes.HANDLE()


class SystemSampler:
    """Sample resource counters without subprocesses or administrator access."""

    def __init__(self):
        self._previous_cpu = None
        self._previous_processes = {}
        self._process_time = None
        self._volume = Path(os.environ.get("SystemRoot", r"C:\Windows")).anchor
        self._kernel = None
        self._disk = None
        if os.name != "nt":
            return
        self._kernel = kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
        handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        filetime = ctypes.POINTER(wintypes.FILETIME)
        entry = ctypes.POINTER(_ProcessEntry)
        self._cpu = _bind(kernel, "GetSystemTimes", boolean, filetime, filetime, filetime)
        self._memory = _bind(kernel, "GlobalMemoryStatusEx", boolean, ctypes.POINTER(_MemoryStatus))
        self._snapshot = _bind(kernel, "CreateToolhelp32Snapshot", handle, dword, dword)
        self._process_first = _bind(kernel, "Process32FirstW", boolean, handle, entry)
        self._process_next = _bind(kernel, "Process32NextW", boolean, handle, entry)
        self._open_process = _bind(kernel, "OpenProcess", handle, dword, boolean, dword)
        self._process_times = _bind(kernel, "GetProcessTimes", boolean, handle, filetime, filetime,
                                    filetime, filetime)
        self._process_memory = _bind(kernel, "K32GetProcessMemoryInfo", boolean, handle,
                                     ctypes.POINTER(_ProcessMemory), dword)
        self._process_io = _bind(kernel, "GetProcessIoCounters", boolean, handle, ctypes.POINTER(_ProcessIO))
        self._close_handle = _bind(kernel, "CloseHandle", boolean, handle)
        count = _bind(kernel, "GetActiveProcessorCount", dword, wintypes.WORD)
        self.logical_processors = count(_ALL_PROCESSOR_GROUPS) or os.cpu_count() or 1
        try:
            self._disk = _DiskCounters()
        except OSError:
            pass

    def close(self):
        if self._disk:
            self._disk.close()

    def sample(self, *, include_processes=False):
        if not self._kernel:
            return SystemMetrics()
        cpu = self._sample_cpu()
        memory_used, memory_total = self._sample_memory()
        disk, disk_read, disk_write = self._disk.sample() if self._disk else (None, None, None)
        try:
            volume = shutil.disk_usage(self._volume) if self._volume else None
        except OSError:
            volume = None
        if include_processes:
            processes = self._sample_processes()
        else:
            processes = None
            self._previous_processes.clear()
            self._process_time = None
        return SystemMetrics(
            cpu_percent=cpu, ram_bytes_used=memory_used, ram_bytes_total=memory_total,
            disk_percent=disk, disk_bytes_used=volume.used if volume else None,
            disk_bytes_total=volume.total if volume else None, disk_read_bytes_per_sec=disk_read,
            disk_write_bytes_per_sec=disk_write, processes=processes or (),
            processes_available=processes is not None,
        )

    def _sample_cpu(self):
        # GetSystemTimes reports only one processor group on machines with more than 64 logical CPUs.
        if self.logical_processors > 64:
            return None
        idle, kernel, user = (wintypes.FILETIME() for _ in range(3))
        if not self._cpu(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        # GetSystemTimes includes idle ticks in kernel time.
        idle, total = _ticks(idle), _ticks(kernel) + _ticks(user)
        previous, self._previous_cpu = self._previous_cpu, (idle, total)
        if previous is None:
            return None
        elapsed = total - previous[1]
        return _cpu_percent(elapsed - (idle - previous[0]), elapsed)

    def _sample_memory(self):
        status = _MemoryStatus(length=ctypes.sizeof(_MemoryStatus))
        if not self._memory(ctypes.byref(status)):
            return None, None
        return status.total_phys - status.available_phys, status.total_phys

    def _process_counters(self, pid):
        handle = self._open_process(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None, None, None, None
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            has_times = self._process_times(handle, *(ctypes.byref(value) for value in times))
            created = _ticks(times[0]) if has_times else None
            cpu = _ticks(times[2]) + _ticks(times[3]) if has_times else None
            memory = _ProcessMemory(size=ctypes.sizeof(_ProcessMemory))
            ram = memory.working_set if self._process_memory(handle, ctypes.byref(memory), memory.size) else None
            io = _ProcessIO()
            total_io = io.read_bytes + io.write_bytes if self._process_io(handle, ctypes.byref(io)) else None
            return created, cpu, ram, total_io
        finally:
            self._close_handle(handle)

    def _sample_processes(self):
        snapshot = self._snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            return None
        try:
            entry = _ProcessEntry(size=ctypes.sizeof(_ProcessEntry))
            if not self._process_first(snapshot, ctypes.byref(entry)):
                return None
            now = time.monotonic()
            seconds = now - self._process_time if self._process_time is not None else 0
            cpu_ticks = seconds * 10_000_000 * self.logical_processors
            current = {}
            rows = []
            while True:
                if entry.pid:
                    created, cpu, ram, io = self._process_counters(entry.pid)
                    # Match the start timestamp as well as PID to survive PID reuse.
                    if created is not None:
                        key = (entry.pid, created)
                        old_cpu, old_io = self._previous_processes.get(key, (None, None))
                        current[key] = cpu, io
                    else:
                        old_cpu = old_io = None
                    busy = (
                        _cpu_percent(cpu - old_cpu, cpu_ticks)
                        if cpu is not None and old_cpu is not None and cpu >= old_cpu else None
                    )
                    io_rate = (
                        (io - old_io) / seconds
                        if seconds > 0 and io is not None and old_io is not None and io >= old_io else None
                    )
                    rows.append(ProcessMetrics(entry.pid, entry.name, busy, ram, io_rate))
                if not self._process_next(snapshot, ctypes.byref(entry)):
                    break
            self._previous_processes = current
            self._process_time = now
            return tuple(rows)
        finally:
            self._close_handle(snapshot)

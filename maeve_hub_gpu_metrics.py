"""Read GPU telemetry from the installed NVIDIA driver."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import csv
from dataclasses import dataclass
import math
import os
from pathlib import Path
import subprocess
import sys


FIELDS = (
    "index", "name", "utilization.gpu", "temperature.gpu", "memory.used",
    "memory.total", "power.draw", "fan.speed",
)


@dataclass(frozen=True)
class GpuMetrics:
    index: int
    name: str
    usage_percent: float | None
    temperature_c: float | None
    vram_used_bytes: int | None
    vram_total_bytes: int | None
    power_watts: float | None
    fan_percent: float | None


def _driver_tool():
    # sys.getwindowsversion is supplied by the Windows Python runtime.
    if sys.platform != "win32":
        return None
    import ctypes

    system = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system)) < len(system):
        return None
    for candidate in (
        Path(system.value) / "nvidia-smi.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA Corporation/NVSMI/nvidia-smi.exe",
    ):
        if candidate.is_file():
            return candidate
    return None


def _number(value, *, maximum=math.inf):
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) and 0 <= number <= maximum else None


def _mib(value):
    number = _number(value)
    return round(number * 2**20) if number is not None else None


def _parse(output):
    readings = []
    for row in csv.reader(output.splitlines(), skipinitialspace=True):
        if len(row) != len(FIELDS):
            continue
        index, name, load, temperature, used, total, power, fan = row
        if not index.isdecimal() or not name:
            continue
        readings.append(GpuMetrics(
            index=int(index), name=name.strip(), usage_percent=_number(load, maximum=100),
            temperature_c=_number(temperature), vram_used_bytes=_mib(used),
            vram_total_bytes=_mib(total), power_watts=_number(power),
            fan_percent=_number(fan, maximum=100),
        ))
    return tuple(sorted(readings, key=lambda reading: reading.index))


def read_gpu_metrics():
    """Return GPU samples, with unavailable fields set to None."""
    tool = _driver_tool()
    if tool is None:
        return ()
    try:
        result = subprocess.run(
            [str(tool), f"--query-gpu={','.join(FIELDS)}", "--format=csv,noheader,nounits"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=2, creationflags=subprocess.CREATE_NO_WINDOW, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return ()
    return _parse(result.stdout)

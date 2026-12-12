"""Change the Windows 11 power mode for the current power source."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from uuid import UUID


@dataclass(frozen=True)
class PowerMode:
    id: str
    label: str
    description: str


@dataclass(frozen=True)
class PowerState:
    modes: tuple[PowerMode, ...]
    current_id: str | None
    source_label: str
    note: str = ""


_MODES = (
    PowerMode("961cc777-2547-4f9d-8174-7d86181b8a7a", "Best power efficiency",
              "Favor lower energy use."),
    PowerMode("00000000-0000-0000-0000-000000000000", "Balanced",
              "Balance performance and energy use."),
    PowerMode("ded574b5-45a0-4f42-8737-46345c09c238", "Best performance",
              "Favor performance, with higher energy use."),
)
_MODE_IDS = frozenset(mode.id for mode in _MODES)
_BLOCKING_PLANS = {
    UUID("a1841308-3541-4fab-bc81-f71556f20b4a"): "Power saver",
    UUID("8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"): "High performance",
}
_SYSTEM_DLL = 0x800
_GUID = ctypes.c_ubyte * 16


class _SystemPowerStatus(ctypes.Structure):
    _fields_ = [
        ("ac_line", wintypes.BYTE),
        ("battery_flag", wintypes.BYTE),
        ("battery_percent", wintypes.BYTE),
        ("energy_saver", wintypes.BYTE),
        ("battery_life_seconds", wintypes.DWORD),
        ("battery_full_life_seconds", wintypes.DWORD),
    ]


def _bind(dll, name, result, *args):
    native = getattr(dll, name)
    native.restype = result
    native.argtypes = args
    return native


def _power_libraries():
    if os.name != "nt":
        raise RuntimeError("Power modes are available on Windows 11.")
    return (ctypes.WinDLL("powrprof.dll", winmode=_SYSTEM_DLL),
            ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=_SYSTEM_DLL))


def _power_source(kernel):
    get_status = _bind(kernel, "GetSystemPowerStatus", wintypes.BOOL, ctypes.POINTER(_SystemPowerStatus))
    status = _SystemPowerStatus()
    if not get_status(ctypes.byref(status)):
        raise RuntimeError("Windows could not report the current power source.")
    if status.ac_line == 1 or status.battery_flag == 128:
        return "AC", "Plugged in", bool(status.energy_saver)
    if status.ac_line == 0:
        return "DC", "On battery", bool(status.energy_saver)
    raise RuntimeError("Windows could not identify the current power source.")


def _current_plan(powrprof, kernel):
    get_plan = _bind(powrprof, "PowerGetActiveScheme", wintypes.DWORD, wintypes.HKEY,
                     ctypes.POINTER(ctypes.POINTER(_GUID)))
    free = _bind(kernel, "LocalFree", ctypes.c_void_p, ctypes.c_void_p)
    value = ctypes.POINTER(_GUID)()
    code = get_plan(None, ctypes.byref(value))
    if code or not value:
        return None
    try:
        return UUID(bytes_le=bytes(value.contents))
    finally:
        free(value)


def _mode_api(powrprof, source, operation):
    return _bind(powrprof, f"Power{operation}UserConfigured{source}PowerMode", wintypes.DWORD,
                 ctypes.POINTER(_GUID))


def _read_mode(powrprof, source):
    value = _GUID()
    code = _mode_api(powrprof, source, "Get")(ctypes.byref(value))
    if code != 0:
        raise RuntimeError(f"Windows could not read the power mode (error {code}).")
    return str(UUID(bytes_le=bytes(value)))


def _state(powrprof, kernel, source, label, energy_saver):
    try:
        current = _read_mode(powrprof, source)
        _mode_api(powrprof, source, "Set")
    except AttributeError:
        return PowerState((), None, label, "This Windows build does not provide power-mode controls.")
    current = current if current in _MODE_IDS else None
    if plan := _BLOCKING_PLANS.get(_current_plan(powrprof, kernel)):
        return PowerState((), current, label, f"Windows is using the {plan} power plan. "
                          "Select the Balanced plan in Windows Power Options to enable power modes.")
    if energy_saver:
        return PowerState(_MODES, current, label, "Energy saver is active and may override this preference.")
    return PowerState(_MODES, current, label)


def read_power_state():
    """Return the Windows power-mode options and preference for the current power source."""
    powrprof, kernel = _power_libraries()
    return _state(powrprof, kernel, *_power_source(kernel))


def set_power_mode(mode_id, *, expected_source=None, report_change=False):
    """Apply and verify a listed power mode and optionally report whether it changed."""
    if mode_id not in _MODE_IDS:
        raise ValueError("Choose a listed Windows power mode.")
    powrprof, kernel = _power_libraries()
    source, label, energy_saver = _power_source(kernel)
    if expected_source is not None and label != expected_source:
        raise RuntimeError("The power source changed. Refresh the settings and choose a mode again.")
    before = _state(powrprof, kernel, source, label, energy_saver)
    if not before.modes:
        raise RuntimeError(before.note)
    if before.current_id == mode_id:
        return (before, False) if report_change else before
    value = _GUID.from_buffer_copy(UUID(mode_id).bytes_le)
    code = _mode_api(powrprof, source, "Set")(ctypes.byref(value))
    if code != 0:
        raise RuntimeError(f"Windows could not set the {label.lower()} power mode (error {code}).")
    if _read_mode(powrprof, source) != mode_id:
        raise RuntimeError("Windows returned a different power mode after applying the selection.")
    after = _state(powrprof, kernel, *_power_source(kernel))
    return (after, True) if report_change else after

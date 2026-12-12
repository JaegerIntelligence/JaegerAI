"""Windows display modes and a fail-safe temporary preview for Maeve Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
from functools import lru_cache
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
import sys
from threading import Lock, Thread


_ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
_ENUM_REGISTRY_SETTINGS = 0xFFFFFFFE
_EDS_ROTATEDMODE = 0x00000004
_ATTACHED = 0x00000001
_PRIMARY = 0x00000004
_MIRRORING = 0x00000008
_CDS_TEST = 0x00000002
_CDS_UPDATEREGISTRY = 0x00000001
_DM_POSITION = 0x00000020
_DM_DISPLAYORIENTATION = 0x00000080
_DM_DISPLAYFIXEDOUTPUT = 0x20000000
_MODE_FIELDS = 0x007C0000  # bpp, width, height, display flags, frequency
_FALLBACK_SECONDS = 20
_COMMAND_TIMEOUT = 15
_MUTEX_NAME = r"Local\MaeveHubDisplayPreview"
_RESULT_MESSAGES = {
    1: "Windows would need to restart to apply this display mode.",
    -1: "The display driver could not apply this mode.",
    -2: "The display driver does not support this mode.",
    -3: "Windows could not save this mode.",
    -4: "Windows rejected the display operation flags.",
    -5: "Windows rejected the display mode parameters.",
    -6: "Windows could not change the mode in the current display configuration.",
}


@dataclass(frozen=True, order=True)
class DisplayMode:
    width: int
    height: int
    refresh_hz: int

    @property
    def label(self):
        refresh = f"{self.refresh_hz} Hz" if self.refresh_hz > 1 else "Default refresh"
        return f"{self.width} × {self.height}  ·  {refresh}"


@dataclass(frozen=True)
class DisplayDevice:
    device_name: str
    label: str
    primary: bool
    current: DisplayMode
    modes: tuple[DisplayMode, ...]
    _identity: tuple = field(default=(), repr=False)


@dataclass(frozen=True)
class DisplayPreview:
    device_name: str
    original: DisplayMode
    selected: DisplayMode
    _channel: "_PreviewProcess" = field(repr=False)


class _Device(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("name", wintypes.WCHAR * 32), ("description", wintypes.WCHAR * 128),
        ("state", wintypes.DWORD), ("device_id", wintypes.WCHAR * 128), ("key", wintypes.WCHAR * 128),
    ]


class _DevMode(ctypes.Structure):
    # DEVMODEW's display union. The fields used for printers share these offsets.
    _fields_ = [
        ("device_name", wintypes.WCHAR * 32), ("spec_version", wintypes.WORD),
        ("driver_version", wintypes.WORD), ("size", wintypes.WORD), ("driver_extra", wintypes.WORD),
        ("fields", wintypes.DWORD), ("x", wintypes.LONG), ("y", wintypes.LONG),
        ("orientation", wintypes.DWORD), ("fixed_output", wintypes.DWORD),
        ("color", ctypes.c_short), ("duplex", ctypes.c_short), ("y_resolution", ctypes.c_short),
        ("tt_option", ctypes.c_short), ("collate", ctypes.c_short), ("form_name", wintypes.WCHAR * 32),
        ("log_pixels", wintypes.WORD), ("bits", wintypes.DWORD), ("width", wintypes.DWORD),
        ("height", wintypes.DWORD), ("display_flags", wintypes.DWORD), ("frequency", wintypes.DWORD),
        ("icm_method", wintypes.DWORD), ("icm_intent", wintypes.DWORD), ("media_type", wintypes.DWORD),
        ("dither_type", wintypes.DWORD), ("reserved_1", wintypes.DWORD), ("reserved_2", wintypes.DWORD),
        ("panning_width", wintypes.DWORD), ("panning_height", wintypes.DWORD),
    ]


def _bind(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


@lru_cache(maxsize=1)
def _apis():
    if sys.platform != "win32":
        raise RuntimeError("Display controls are available on Windows.")
    user = ctypes.WinDLL("user32.dll", winmode=0x800)
    dword, name = wintypes.DWORD, wintypes.LPCWSTR
    mode_ptr = ctypes.POINTER(_DevMode)
    return (
        _bind(user, "EnumDisplayDevicesW", wintypes.BOOL, name, dword, ctypes.POINTER(_Device), dword),
        _bind(user, "EnumDisplaySettingsExW", wintypes.BOOL, name, dword, mode_ptr, dword),
        _bind(user, "ChangeDisplaySettingsExW", wintypes.LONG,
              name, mode_ptr, wintypes.HWND, dword, ctypes.c_void_p),
    )


def _devices(parent=None, flags=0):
    enumerate_device = _apis()[0]
    index = 0
    while True:
        device = _Device(size=ctypes.sizeof(_Device))
        if not enumerate_device(parent, index, ctypes.byref(device), flags):
            return
        yield device
        index += 1


def _native_mode(name, index):
    settings = _apis()[1]
    mode = _DevMode(size=ctypes.sizeof(_DevMode))
    return mode if settings(name, index, ctypes.byref(mode), _EDS_ROTATEDMODE) else None


def _mode(mode):
    return DisplayMode(mode.width, mode.height, mode.frequency)


def _signature(mode):
    return (*_output_signature(mode), mode.x, mode.y)


def _mode_values(mode):
    return mode.width, mode.height, mode.refresh_hz


def _output_signature(mode):
    return _mode(mode), mode.bits, mode.orientation, mode.display_flags, mode.fixed_output


def _active_displays():
    for device in _devices():
        if not device.state & _ATTACHED or device.state & _MIRRORING:
            continue
        monitors = list(_devices(device.name, flags=1))  # EDD_GET_DEVICE_INTERFACE_NAME
        attached = [monitor for monitor in monitors if monitor.state & _ATTACHED] or monitors[:1]
        monitor_ids = tuple(sorted(monitor.device_id or monitor.key for monitor in attached))
        identity = (device.device_id, device.key, monitor_ids)
        label = ", ".join(dict.fromkeys(monitor.description for monitor in attached if monitor.description))
        yield device, label or device.description, identity


def _supported_modes(name, current):
    options = {}
    index = 0
    while (mode := _native_mode(name, index)) is not None:
        index += 1
        if (mode.width > 0 and mode.height > 0 and mode.frequency > 1 and mode.bits == current.bits
                and mode.orientation == current.orientation and mode.display_flags == current.display_flags):
            options.setdefault(_mode(mode), mode)
    return options


def list_displays():
    """Return active Windows display sources and their supported modes."""
    displays = []
    for device, monitor_name, identity in _active_displays():
        current = _native_mode(device.name, _ENUM_CURRENT_SETTINGS)
        if current is None or not current.width or not current.height:
            continue
        primary = bool(device.state & _PRIMARY)
        number = device.name.rpartition("DISPLAY")[2]
        label = f"Display {number} · {monitor_name}" if number.isdecimal() else monitor_name
        if primary:
            label += " (Primary)"
        modes = tuple(sorted(_supported_modes(device.name, current), reverse=True))
        displays.append(DisplayDevice(device.name, label, primary, _mode(current), modes, identity))
    return tuple(sorted(displays, key=lambda device: not device.primary))


def _change(name, native, flags=0):
    change = _apis()[2]
    result = change(name, ctypes.byref(native) if native is not None else None, None, flags, None)
    if result:
        raise RuntimeError(_RESULT_MESSAGES.get(result, f"Windows returned display error {result}."))


def _mode_request(source, *, position=False):
    mode = _DevMode.from_buffer_copy(bytes(source))
    mode.driver_extra = 0
    mode.fields = _MODE_FIELDS | (source.fields & (_DM_DISPLAYORIENTATION | _DM_DISPLAYFIXEDOUTPUT))
    if position and source.fields & _DM_POSITION:
        mode.fields |= _DM_POSITION
    return mode


def _read_exact_device(name, identity):
    if not any(device.name == name and candidate == identity for device, _, candidate in _active_displays()):
        raise RuntimeError("The selected display changed or disconnected. Refresh the display list.")
    current = _native_mode(name, _ENUM_CURRENT_SETTINGS)
    if current is None:
        raise RuntimeError("Windows could not read the selected display mode.")
    return current


def _expected_identity(raw):
    adapter, key, monitors = raw
    return adapter, key, tuple(monitors)


def _prepare_preview(name, identity, current_mode, new_mode):
    original = _read_exact_device(name, identity)
    if _mode(original) != current_mode:
        raise RuntimeError("The current display mode changed. Refresh the display list.")
    options = _supported_modes(name, original)
    if new_mode == current_mode or new_mode not in options:
        raise RuntimeError("Choose a different display mode from the current list.")
    target = _mode_request(options[new_mode])
    target.fields &= ~_DM_DISPLAYFIXEDOUTPUT
    target.fixed_output = 0
    if original.fields & _DM_DISPLAYFIXEDOUTPUT:
        target.fields |= _DM_DISPLAYFIXEDOUTPUT
        target.fixed_output = original.fixed_output
    _change(name, target, _CDS_TEST)
    _change(name, _mode_request(original, position=True), _CDS_TEST)
    if _signature(_read_exact_device(name, identity)) != _signature(original):
        raise RuntimeError("The current display configuration changed. Refresh the display list.")
    saved = _native_mode(name, _ENUM_REGISTRY_SETTINGS)
    if saved is None:
        raise RuntimeError("Windows could not read the saved display mode.")
    return original, target, saved


def _restore(name, identity, original):
    current = _read_exact_device(name, identity)
    if _signature(current) == _signature(original):
        return
    try:
        _change(name, _mode_request(original, position=True))
        if _signature(_read_exact_device(name, identity)) == _signature(original):
            return
    except RuntimeError:
        pass
    # The stored user mode remains intact until a preview is confirmed.
    _read_exact_device(name, identity)
    _change(name, None)
    current = _read_exact_device(name, identity)
    if _signature(current) != _signature(original):
        raise RuntimeError("The exact previous display mode could not be restored. Windows reloaded its saved mode.")


def _keep(name, identity, expected, saved):
    current = _read_exact_device(name, identity)
    if _signature(current) != _signature(expected):
        raise RuntimeError("The display mode changed during the preview. The Hub could not keep it.")
    persisted = _native_mode(name, _ENUM_REGISTRY_SETTINGS)
    if persisted is None or _signature(persisted) != _signature(saved):
        raise RuntimeError("The saved display mode changed during the preview. The Hub could not keep it.")
    try:
        _change(name, _mode_request(expected, position=True), _CDS_UPDATEREGISTRY)
        persisted = _native_mode(name, _ENUM_REGISTRY_SETTINGS)
        if persisted is None or _output_signature(persisted) != _output_signature(expected):
            raise RuntimeError("Windows did not save the selected display mode.")
    except RuntimeError:
        # A restart-required result can still write the registry. Put the old saved
        # mode back before the preview is reverted by the worker.
        _change(name, _mode_request(saved, position=True), _CDS_UPDATEREGISTRY)
        raise


class _PreviewProcess:
    """Keep the native preview alive only while its controlling pipe is open."""

    def __init__(self):
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), "--preview-worker"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError as error:
            raise RuntimeError("Windows could not start the display preview.") from error
        self.responses = SimpleQueue()
        self.lock = Lock()
        self.finished = False
        Thread(target=self._read, name="Display preview status", daemon=True).start()

    def _read(self):
        try:
            with self.process.stdout:
                for line in self.process.stdout:
                    self.responses.put(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            self.responses.put({"status": "closed"})
            self.process.wait()

    def send(self, message):
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError):
            # The helper may already have reverted and sent a terminal result.
            pass

    def receive(self):
        try:
            reply = self.responses.get(timeout=_COMMAND_TIMEOUT)
        except Empty:
            self.close()
            raise RuntimeError("Windows did not respond. The display preview will revert automatically.") from None
        if reply["status"] == "error":
            raise RuntimeError(reply["message"])
        if reply["status"] == "closed":
            raise RuntimeError("The Hub lost contact with the Windows display preview.")
        return reply["status"]

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass

    def finish(self, action):
        with self.lock:
            if self.finished:
                return
            try:
                self.send(action)
                result = self.receive()
                if action == "keep" and result != "kept":
                    raise RuntimeError("The confirmation period ended. Windows reverted the display.")
                return result
            finally:
                self.finished = True
                self.close()


def preview_display_mode(device, mode):
    """Apply a supported mode temporarily and start automatic recovery."""
    if mode not in device.modes or mode == device.current:
        raise RuntimeError("Choose a different display mode from the current list.")
    channel = _PreviewProcess()
    try:
        channel.send((device.device_name, device._identity, _mode_values(device.current), _mode_values(mode)))
        if channel.receive() != "preview":
            raise RuntimeError("Windows did not start the display preview.")
    except BaseException:
        channel.close()
        raise
    return DisplayPreview(device.device_name, device.current, mode, channel)


def confirm_display_mode(preview):
    """Save the previewed mode and return the watchdog's terminal acknowledgement."""
    return preview._channel.finish("keep")


def revert_display_mode(preview):
    """Restore the mode that was active before the preview."""
    preview._channel.finish("revert")


def _mutex():
    kernel = ctypes.WinDLL("kernel32.dll", winmode=0x800)
    handle = _bind(kernel, "CreateMutexW", wintypes.HANDLE, ctypes.c_void_p, wintypes.BOOL,
                   wintypes.LPCWSTR)(None, False, _MUTEX_NAME)
    close = _bind(kernel, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    wait = _bind(kernel, "WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
    if not handle or wait(handle, 0) not in (0, 0x80):
        if handle:
            close(handle)
        raise RuntimeError("A display preview is already running or Windows could not start one.")
    return handle, _bind(kernel, "ReleaseMutex", wintypes.BOOL, wintypes.HANDLE), close


def _notify(status, message=""):
    print(json.dumps({"status": status, "message": message}), flush=True)


def _preview_worker():
    name, raw_identity, source, requested = json.loads(sys.stdin.readline())
    identity = _expected_identity(raw_identity)
    handle, release, close = _mutex()
    try:
        original, target, saved = _prepare_preview(name, identity, DisplayMode(*source), DisplayMode(*requested))
        commands = SimpleQueue()

        def listen():
            try:
                # One small message per preview. A raw pipe read avoids holding
                # Python's buffered stdin lock while the watchdog times out.
                commands.put(json.loads(os.read(sys.stdin.fileno(), 128)))
            except (OSError, ValueError):
                commands.put(None)  # A closed controlling pipe counts as Revert.

        Thread(target=listen, name="Display preview control", daemon=True).start()
        restore = True
        try:
            _change(name, target)
            expected = _read_exact_device(name, identity)
            if _output_signature(expected) != _output_signature(target):
                raise RuntimeError("Windows did not apply the selected mode with the existing display settings.")
            _notify("preview")
            try:
                action = commands.get(timeout=_FALLBACK_SECONDS)
            except Empty:
                action = None
            if action == "keep":
                _keep(name, identity, expected, saved)
                restore = False
        finally:
            if restore:
                _restore(name, identity, original)
        _notify("reverted" if restore else "kept")
    finally:
        release(handle)
        close(handle)


if __name__ == "__main__" and sys.argv[1:] == ["--preview-worker"]:
    try:
        _preview_worker()
    except (OSError, RuntimeError, ValueError) as error:
        _notify("error", str(error))

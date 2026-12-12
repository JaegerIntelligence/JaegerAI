"""Local Xbox controller events for the focused Hub window."""

from __future__ import annotations
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import atexit
import ctypes
from math import inf
from threading import Lock
from time import monotonic
from uuid import UUID


_SYSTEM32 = 0x00000800  # LOAD_LIBRARY_SEARCH_SYSTEM32
_DPAD = ((0x0001, "up"), (0x0002, "down"), (0x0004, "left"), (0x0008, "right"))
_DPAD_MASK = 0x000F
_A_BUTTON = 0x1000
_B_BUTTON = 0x2000
_STICK_PRESS = 18000
_STICK_RELEASE = 11500
_REPEAT_DELAY = 0.36
_REPEAT_INTERVAL = 0.12
_DISCONNECTED_POLL_INTERVAL = 0.5


class _XInputGamepad(ctypes.Structure):
    _fields_ = [
        ("buttons", ctypes.c_uint16),
        ("left_trigger", ctypes.c_uint8),
        ("right_trigger", ctypes.c_uint8),
        ("left_x", ctypes.c_int16),
        ("left_y", ctypes.c_int16),
        ("right_x", ctypes.c_int16),
        ("right_y", ctypes.c_int16),
    ]


class _XInputState(ctypes.Structure):
    _fields_ = [("packet_number", ctypes.c_uint32), ("gamepad", _XInputGamepad)]


def _load_xinput():
    # XInput's documented state covers the D-pad, sticks, and face buttons.
    for name in ("XInput1_4.dll", "XInput9_1_0.dll"):
        try:
            get_state = ctypes.WinDLL(name, winmode=_SYSTEM32).XInputGetState
        except (AttributeError, OSError):
            continue
        get_state.argtypes = (ctypes.c_uint32, ctypes.POINTER(_XInputState))
        get_state.restype = ctypes.c_uint32
        return get_state
    return None


def _com_method(instance, slot, result, *arguments):
    table = ctypes.cast(instance, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *arguments)(table[slot])


class _GameInputGuide:
    # The interface ID and method slots are defined by Microsoft's GameInput v2 header.
    # https://github.com/microsoftconnect/GameInput/blob/main/include/v2/GameInput.h
    _V2_ID = UUID("BBAA66D2-837A-40F7-A303-917D500955F4").bytes_le
    _GUIDE = 0x00000001
    _QUERY_INTERFACE = 0
    _RELEASE = 2
    _REGISTER_SYSTEM_BUTTON = 9
    _UNREGISTER_CALLBACK = 12

    def __init__(self, runtime):
        self._runtime = runtime
        self._instance = ctypes.c_void_p()
        self._token = ctypes.c_uint64()
        self._lock = Lock()
        self._active = False
        self._pressed = False
        pointer = ctypes.c_void_p
        callback_type = ctypes.WINFUNCTYPE(
            None, ctypes.c_uint64, pointer, pointer, ctypes.c_uint64, ctypes.c_uint32, ctypes.c_uint32
        )
        self._callback = callback_type(self._receive)
        create = self._runtime.GameInputCreate
        create.argtypes = (ctypes.POINTER(pointer),)
        create.restype = ctypes.c_int32

        legacy = pointer()
        if create(ctypes.byref(legacy)) < 0 or not legacy:
            raise OSError("GameInput could not initialize")
        try:
            iid = (ctypes.c_ubyte * 16).from_buffer_copy(self._V2_ID)
            query = _com_method(legacy, self._QUERY_INTERFACE, ctypes.c_int32, pointer, ctypes.POINTER(pointer))
            if query(legacy, ctypes.byref(iid), ctypes.byref(self._instance)) < 0 or not self._instance:
                raise OSError("GameInput v2 is unavailable")
        finally:
            _com_method(legacy, self._RELEASE, ctypes.c_uint32)(legacy)

        register = _com_method(
            self._instance, self._REGISTER_SYSTEM_BUTTON, ctypes.c_int32,
            pointer, ctypes.c_uint32, pointer, callback_type, ctypes.POINTER(ctypes.c_uint64),
        )
        if register(self._instance, None, self._GUIDE, None, self._callback, ctypes.byref(self._token)) < 0:
            _com_method(self._instance, self._RELEASE, ctypes.c_uint32)(self._instance)
            raise OSError("GameInput could not register for the Xbox button")

    def _receive(self, _token, _context, _device, _timestamp, current, previous):
        # This can run on a GameInput worker thread. The UI only reads during polling.
        if current & self._GUIDE and not previous & self._GUIDE:
            with self._lock:
                self._pressed = self._active

    def suspend(self) -> None:
        with self._lock:
            self._active = False
            self._pressed = False

    def take_press(self) -> bool:
        with self._lock:
            self._active = True
            pressed = self._pressed
            self._pressed = False
        return pressed

    def close(self) -> None:
        # Unregister waits for any active callback before its Python reference is released.
        unregister = _com_method(self._instance, self._UNREGISTER_CALLBACK, ctypes.c_bool, ctypes.c_uint64)
        unregister(self._instance, self._token)
        _com_method(self._instance, self._RELEASE, ctypes.c_uint32)(self._instance)


def _load_guide() -> _GameInputGuide | None:
    for name in ("GameInput.dll", "GameInputRedist.dll"):
        try:
            return _GameInputGuide(ctypes.WinDLL(name, winmode=_SYSTEM32))
        except (AttributeError, OSError):
            continue
    return None


def _navigation_direction(pad: _XInputGamepad, held: str | None) -> str | None:
    if pad.buttons & _DPAD_MASK:
        return next(direction for mask, direction in _DPAD if pad.buttons & mask)
    if abs(pad.left_x) > abs(pad.left_y):
        axis = pad.left_x
        direction = "right" if axis > 0 else "left"
    else:
        axis = pad.left_y
        direction = "up" if axis > 0 else "down"
    threshold = _STICK_RELEASE if direction == held else _STICK_PRESS
    return direction if abs(axis) >= threshold else None


class ControllerInput:
    """Poll on the UI thread while focused. Reset when focus is lost, close on exit."""

    def __init__(self):
        self._get_state = _load_xinput()
        self._guide = _load_guide()
        self._slot = None
        self._scan_at = 0.0
        self._state = _XInputState()
        self.reset()
        if self._guide is not None:
            atexit.register(self.close)

    @property
    def connected(self) -> bool:
        return self._slot is not None

    @property
    def guide_supported(self) -> bool:
        """Windows registered a Guide callback. Its delivery follows OS focus policy."""
        return self._guide is not None

    def reset(self) -> None:
        """Drop pending events and ignore controls already held when polling resumes."""
        self._priming = True
        self._buttons = 0
        self._direction = None
        self._repeat_at = inf
        if self._guide is not None:
            self._guide.suspend()

    def _poll_gamepad(self, now: float) -> _XInputGamepad | None:
        if self._get_state is None:
            return None
        state = ctypes.byref(self._state)
        if self._slot is not None and self._get_state(self._slot, state) == 0:
            return self._state.gamepad
        self._slot = None
        if now < self._scan_at:
            return None
        self._scan_at = now + _DISCONNECTED_POLL_INTERVAL
        for slot in range(4):
            if self._get_state(slot, state) == 0:
                self._slot = slot
                self._priming = True
                return self._state.gamepad
        return None

    def poll(self) -> tuple[str, ...]:
        """Return discrete presses plus directional repeats. Guide, B, and A take priority."""
        now = monotonic()
        pad = self._poll_gamepad(now)
        guide = self._guide is not None and self._guide.take_press()
        if pad is None:
            return ("guide",) if guide else ()

        direction = _navigation_direction(pad, self._direction)
        pressed = pad.buttons & ~self._buttons
        self._buttons = pad.buttons
        if self._priming:
            self._priming = False
            self._direction = direction
            self._repeat_at = inf
            return ("guide",) if guide else ()

        navigation = None
        if direction != self._direction:
            self._direction = direction
            self._repeat_at = now + _REPEAT_DELAY
            navigation = direction
        elif direction is not None and now >= self._repeat_at:
            self._repeat_at = now + _REPEAT_INTERVAL
            navigation = direction

        if guide:
            return ("guide",)
        if pressed & _B_BUTTON:
            return ("back",)
        if pressed & _A_BUTTON:
            return ("accept",)
        return (navigation,) if navigation is not None else ()

    def close(self) -> None:
        self._get_state = None
        self._slot = None
        if self._guide is not None:
            self._guide.close()
            self._guide = None
            atexit.unregister(self.close)

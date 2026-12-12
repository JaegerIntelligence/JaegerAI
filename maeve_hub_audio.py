"""Read and change the current Windows user's default audio endpoints."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from uuid import UUID


FLOWS = {"output": 0, "input": 1}
ROLES = (0, 1, 2)  # Console, Multimedia, Communications.
CLSCTX_INPROC_SERVER = 1
DEVICE_STATE_ACTIVE = 1
E_NOTFOUND = 0x80070490
RPC_E_CHANGED_MODE = 0x80010106
VT_LPWSTR = 31


@dataclass(frozen=True)
class AudioDevice:
    id: str
    name: str
    is_default: bool
    is_communications_default: bool
    is_multimedia_default: bool = False


@dataclass(frozen=True)
class AudioDevices:
    inputs: tuple[AudioDevice, ...]
    outputs: tuple[AudioDevice, ...]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("part1", wintypes.DWORD), ("part2", wintypes.WORD), ("part3", wintypes.WORD),
        ("part4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(UUID(value).bytes_le)


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]


class _PropertyData(ctypes.Union):
    # A counted pointer is the widest native PROPVARIANT union member.
    _fields_ = [("text", ctypes.c_void_p), ("counted_pointer", ctypes.c_void_p * 2)]


class _PropertyVariant(ctypes.Structure):
    _fields_ = [("type", wintypes.WORD), ("reserved", wintypes.WORD * 3), ("value", _PropertyData)]


_FRIENDLY_NAME = "A45C254E-DF1C-4EFD-8020-67D146A850E0"
_ENUMERATOR_CLASS = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_ENUMERATOR_INTERFACE = "A95664D2-9614-4F35-A746-DE8DB63617E6"
# Windows has no documented desktop setter equivalent to GetDefaultAudioEndpoint.
_POLICY_CLASS = "870AF99C-171D-4F9E-AF0D-E63DF40C2BC9"
_POLICY_INTERFACE = "F8679F50-850A-41CF-9C72-430F290290C8"


def _check(result, action):
    if result < 0:
        raise RuntimeError(f"{action} (Windows error 0x{result & 0xFFFFFFFF:08X}).")


def _invoke(pointer, method, result_type, argument_types=(), *args):
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    method_type = ctypes.WINFUNCTYPE(result_type, ctypes.c_void_p, *argument_types)
    return method_type(table[method])(pointer, *args)


@contextmanager
def _release(pointer):
    try:
        yield pointer
    finally:
        if pointer.value:
            _invoke(pointer, 2, wintypes.ULONG)  # IUnknown::Release


def _bind(library, name, result_type, *argument_types):
    method = getattr(library, name)
    method.restype = result_type
    method.argtypes = argument_types
    return method


class _AudioSession:
    def __init__(self, ole, enumerator):
        self.ole = ole
        self.enumerator = enumerator

    def default_id(self, flow, role):
        endpoint = ctypes.c_void_p()
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint
        result = _invoke(self.enumerator, 4, ctypes.c_long,
                         (ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
                         flow, role, ctypes.byref(endpoint))
        if result & 0xFFFFFFFF == E_NOTFOUND:
            return None
        _check(result, "Could not read the default audio device")
        with _release(endpoint):
            return self._endpoint_id(endpoint)

    def devices(self, flow):
        active = ctypes.c_void_p()
        # IMMDeviceEnumerator::EnumAudioEndpoints
        result = _invoke(self.enumerator, 3, ctypes.c_long,
                         (ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)),
                         flow, DEVICE_STATE_ACTIVE, ctypes.byref(active))
        _check(result, "Could not list Windows audio devices")
        with _release(active):
            defaults = tuple(self.default_id(flow, role) for role in ROLES)
            count = wintypes.UINT()
            _check(_invoke(active, 3, ctypes.c_long, (ctypes.POINTER(wintypes.UINT),), ctypes.byref(count)),
                   "Could not read the audio device count")
            devices = []
            for index in range(count.value):
                endpoint = ctypes.c_void_p()
                result = _invoke(active, 4, ctypes.c_long, (wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)),
                                 index, ctypes.byref(endpoint))
                _check(result, "Could not read an audio device")
                with _release(endpoint):
                    identifier = self._endpoint_id(endpoint)
                    devices.append(AudioDevice(
                        identifier, self._endpoint_name(endpoint) or identifier,
                        identifier == defaults[0], identifier == defaults[2], identifier == defaults[1],
                    ))
        return tuple(sorted(devices, key=lambda device: (device.name.casefold(), device.id)))

    def _endpoint_id(self, endpoint):
        value = ctypes.c_void_p()
        _check(_invoke(endpoint, 5, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(value)),
               "Could not read an audio device ID")
        try:
            return ctypes.wstring_at(value)
        finally:
            self.ole.CoTaskMemFree(value)

    def _endpoint_name(self, endpoint):
        store = ctypes.c_void_p()
        result = _invoke(endpoint, 4, ctypes.c_long, (wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)),
                         0, ctypes.byref(store))  # IMMDevice::OpenPropertyStore, STGM_READ
        if result < 0:
            return None
        key = _PropertyKey(_GUID.parse(_FRIENDLY_NAME), 14)
        value = _PropertyVariant()
        with _release(store):
            result = _invoke(store, 5, ctypes.c_long, (ctypes.POINTER(_PropertyKey),
                             ctypes.POINTER(_PropertyVariant)), ctypes.byref(key), ctypes.byref(value))
            try:
                if result >= 0 and value.type == VT_LPWSTR and value.value.text:
                    return ctypes.wstring_at(value.value.text)
                return None
            finally:
                self.ole.PropVariantClear(ctypes.byref(value))

    @contextmanager
    def policy(self):
        with _release(_create(self.ole, _POLICY_CLASS, _POLICY_INTERFACE,
                              "Windows audio default switching is unavailable")) as policy:
            def set_role(identifier, role):
                # IPolicyConfig::SetDefaultEndpoint, Win7+ interface layout.
                result = _invoke(policy, 13, ctypes.c_long, (wintypes.LPCWSTR, ctypes.c_int), identifier, role)
                _check(result, "Windows could not set the selected default audio device")

            yield set_role


def _create(ole, class_id, interface_id, action):
    instance = ctypes.c_void_p()
    _check(ole.CoCreateInstance(ctypes.byref(_GUID.parse(class_id)), None, CLSCTX_INPROC_SERVER,
                                ctypes.byref(_GUID.parse(interface_id)), ctypes.byref(instance)), action)
    return instance


@contextmanager
def _open_audio():
    if os.name != "nt":
        raise RuntimeError("Audio device controls require Windows.")
    ole = ctypes.WinDLL("ole32.dll", winmode=0x800)
    _bind(ole, "CoInitializeEx", ctypes.c_long, ctypes.c_void_p, wintypes.DWORD)
    _bind(ole, "CoUninitialize", None)
    _bind(ole, "CoCreateInstance", ctypes.c_long, ctypes.POINTER(_GUID), ctypes.c_void_p,
          wintypes.DWORD, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
    _bind(ole, "CoTaskMemFree", None, ctypes.c_void_p)
    _bind(ole, "PropVariantClear", ctypes.c_long, ctypes.POINTER(_PropertyVariant))
    result = ole.CoInitializeEx(None, 2)
    if result < 0 and result & 0xFFFFFFFF != RPC_E_CHANGED_MODE:
        _check(result, "Could not initialize Windows audio")
    try:
        with _release(_create(ole, _ENUMERATOR_CLASS, _ENUMERATOR_INTERFACE,
                              "Could not connect to Windows audio")) as enumerator:
            yield _AudioSession(ole, enumerator)
    finally:
        if result >= 0:
            ole.CoUninitialize()


def list_audio_devices():
    """Return active microphone and speaker endpoints plus their current defaults."""
    with _open_audio() as audio:
        return AudioDevices(inputs=audio.devices(FLOWS["input"]), outputs=audio.devices(FLOWS["output"]))


def _switch_roles(audio, flow, device):
    original = tuple(audio.default_id(flow, role) for role in ROLES)
    if all(identifier == device.id for identifier in original):
        return False
    if None in original:
        raise RuntimeError("Windows has no current default for one of the audio roles. Refresh the audio devices.")
    with audio.policy() as set_role:
        try:
            for role, identifier in zip(ROLES, original):
                if identifier != device.id:
                    set_role(device.id, role)
            if any(audio.default_id(flow, role) != device.id for role in ROLES):
                raise RuntimeError("Windows did not confirm all three audio defaults.")
        except RuntimeError as error:
            restored = True
            for role in reversed(ROLES):
                try:
                    if original[role] != device.id and audio.default_id(flow, role) == device.id:
                        set_role(original[role], role)
                except RuntimeError:
                    restored = False
            try:
                restored = restored and all(audio.default_id(flow, role) == original[role] for role in ROLES)
            except RuntimeError:
                restored = False
            detail = ("The previous audio defaults were restored." if restored
                      else "Windows could not restore every previous audio default. Check the current selections.")
            raise RuntimeError(f"{error} {detail}") from error
    return True


def set_default_audio_device(kind, device_id, *, report_change=False):
    """Set an active endpoint for all Windows audio roles and optionally report whether it changed."""
    if kind not in FLOWS:
        raise ValueError("Choose an audio input or output.")
    with _open_audio() as audio:
        flow = FLOWS[kind]
        device = next((item for item in audio.devices(flow) if item.id == device_id), None)
        if device is None:
            raise RuntimeError("The selected audio device is no longer active. Refresh the device list.")
        changed = _switch_roles(audio, flow, device)
    message = f"Windows default {kind} set to {device.name}, including communications."
    return (message, changed) if report_change else message

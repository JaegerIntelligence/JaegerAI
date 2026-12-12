"""Store the optional ESV API key with Windows user-scope DPAPI."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import tempfile


KEY_PATH = Path(__file__).resolve().parent / "data" / "esv-api-key.bin"
_MAX_KEY_SIZE = 4096
_MAX_BLOB_SIZE = 64 * 1024
_CRYPTPROTECT_UI_FORBIDDEN = 0x01
_READ_ERROR = "Could not read the saved ESV API key."
_WRITE_ERROR = "Could not save the ESV API key."
_INVALID_KEY = "Enter the ESV API key without spaces or line breaks."


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _check_key(key):
    if not isinstance(key, str) or not 1 <= len(key) <= _MAX_KEY_SIZE:
        raise ValueError(_INVALID_KEY)
    if any(not 33 <= ord(character) <= 126 for character in key):
        raise ValueError(_INVALID_KEY)


def _dpapi(data, *, protect):
    error_message = _WRITE_ERROR if protect else _READ_ERROR
    if os.name != "nt":
        raise OSError(error_message)
    try:
        crypt32 = ctypes.WinDLL("crypt32")
        kernel32 = ctypes.WinDLL("kernel32")
    except OSError:
        raise OSError(error_message) from None

    blob_pointer = ctypes.POINTER(_DataBlob)
    if protect:
        transform = crypt32.CryptProtectData
        description_type = wintypes.LPCWSTR
    else:
        transform = crypt32.CryptUnprotectData
        description_type = ctypes.POINTER(wintypes.LPWSTR)
    transform.argtypes = (
        blob_pointer, description_type, blob_pointer, wintypes.LPVOID,
        wintypes.LPVOID, wintypes.DWORD, blob_pointer,
    )
    transform.restype = wintypes.BOOL
    release = kernel32.LocalFree
    release.argtypes = (wintypes.HLOCAL,)
    release.restype = wintypes.HLOCAL

    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = _DataBlob(len(data), buffer)
    result = _DataBlob()
    maximum_size = _MAX_BLOB_SIZE if protect else _MAX_KEY_SIZE
    try:
        success = transform(
            ctypes.byref(source), None, None, None, None,
            _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result),
        )
        if not success or not result.data or not 1 <= result.size <= maximum_size:
            raise OSError(error_message)
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(buffer, 0, len(buffer))
        if result.data:
            if not protect:
                ctypes.memset(result.data, 0, result.size)
            release(ctypes.cast(result.data, wintypes.HLOCAL))


def load_key(*, path=KEY_PATH) -> str | None:
    """Read and decrypt a saved key or return None when no key is stored."""
    try:
        with Path(path).open("rb") as file:
            protected = file.read(_MAX_BLOB_SIZE + 1)
    except FileNotFoundError:
        return None
    except OSError:
        raise OSError(_READ_ERROR) from None
    if not 1 <= len(protected) <= _MAX_BLOB_SIZE:
        raise OSError(_READ_ERROR)
    try:
        key = _dpapi(protected, protect=False).decode("ascii")
        _check_key(key)
    except ValueError:
        raise OSError(_READ_ERROR) from None
    return key


def save_key(key: str, *, path=KEY_PATH) -> None:
    """Encrypt the key for the current Windows user and replace the stored blob."""
    _check_key(key)
    protected = _dpapi(key.encode("ascii"), protect=True)
    destination = Path(path)
    temporary = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=destination.parent, prefix=".esv-key-", delete=False,
        ) as file:
            temporary = Path(file.name)
            file.write(protected)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, destination)
    except OSError:
        raise OSError(_WRITE_ERROR) from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def remove_key(*, path=KEY_PATH) -> None:
    """Remove the saved blob if present."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        raise OSError("Could not remove the saved ESV API key.") from None


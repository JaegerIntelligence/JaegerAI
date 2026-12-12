"""Inspect and install reviewed driver updates from the Windows Update catalog."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import base64
import csv
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from uuid import UUID


_OPTIONAL_UPDATES = "ms-settings:windowsupdate-optionalupdates"
_SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
_POWERSHELL = _SYSTEM32 / "WindowsPowerShell/v1.0/powershell.exe"


@dataclass(frozen=True)
class DriverUpdate:
    update_id: str
    revision: int
    title: str
    provider: str
    driver_class: str
    hardware_id: str
    driver_date: str
    download_bytes: int
    eula_text: str | None
    can_install: bool
    may_request_input: bool = False


@dataclass(frozen=True)
class DriverUpdateScan:
    updates: tuple[DriverUpdate, ...]
    count: int
    complete: bool

    def summary(self):
        if self.count:
            found = "1 applicable driver update" if self.count == 1 else f"{self.count} applicable driver updates"
            lines = [f"Windows Update found {found}."]
            lines.extend(f"• {update.title}" for update in self.updates)
            if self.count > len(self.updates):
                lines.append(f"Showing the first {len(self.updates)}.")
        else:
            lines = ["Windows Update returned no applicable driver updates." if self.complete
                     else "The partial Windows Update search returned no driver candidates."]
        if not self.complete:
            lines.append("Windows Update reported errors during this search, so the results may be incomplete.")
        lines.append("This check covers the Windows Update catalog.")
        return "\n".join(lines)


_DISPLAY_DRIVERS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$drivers = Get-CimInstance Win32_PnPSignedDriver -Filter "DeviceClass = 'DISPLAY'" |
    Select-Object -First 8 DeviceName, DriverVersion
ConvertTo-Json -Compress -InputObject @($drivers)
"""

_SEARCH_DRIVERS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$session = New-Object -ComObject Microsoft.Update.Session
$session.ClientApplicationID = 'MaeveAI'
$searcher = $session.CreateUpdateSearcher()
$searcher.Online = $true
$result = $searcher.Search("IsInstalled = 0 AND IsHidden = 0 AND Type = 'Driver'")
$updates = @(
    for ($index = 0; $index -lt [Math]::Min($result.Updates.Count, 10); $index++) {
        $update = $result.Updates.Item($index)
        $eula = $null
        $termsKnown = $update.EulaAccepted
        if (-not $termsKnown) {
            try {
                $eula = [string]$update.EulaText
                $termsKnown = -not [string]::IsNullOrWhiteSpace($eula) -and $eula.Length -le 100000
            } catch {}
        }
        @{
            update_id = [string]$update.Identity.UpdateID
            revision = [int]$update.Identity.RevisionNumber
            title = [string]$update.Title
            provider = [string]$update.DriverProvider
            driver_class = [string]$update.DriverClass
            hardware_id = [string]$update.DriverHardwareID
            driver_date = if ($update.DriverVerDate) { $update.DriverVerDate.ToString('yyyy-MM-dd') } else { '' }
            download_bytes = [long]$update.MaxDownloadSize
            eula_text = if ($termsKnown) { $eula } else { $null }
            can_install = [bool]($termsKnown -and $update.BundledUpdates.Count -eq 0)
            may_request_input = [bool]$update.InstallationBehavior.CanRequestUserInput
        }
    }
)
ConvertTo-Json -Compress -InputObject @{
    result = [int]$result.ResultCode
    count = $result.Updates.Count
    updates = $updates
}
"""

# The elevated process accepts only a canonical GUID, its revision, and an optional
# digest of the reviewed license. The boolean records whether the package could
# prompt when reviewed. No project script runs elevated.
_INSTALL_DRIVER = r"""
$ErrorActionPreference = 'Stop'
$PSModuleAutoLoadingPreference = 'None'
try {
    $session = [Activator]::CreateInstance([Type]::GetTypeFromProgID('Microsoft.Update.Session'))
    $session.ClientApplicationID = 'MaeveAI'
    $searcher = $session.CreateUpdateSearcher()
    $searcher.Online = $true
    $result = $searcher.Search("IsInstalled = 0 AND IsHidden = 0 AND Type = 'Driver' AND UpdateID = '$updateId' AND RevisionNumber = $revision")
    if ($result.ResultCode -ne 2) { exit 11 }
    if ($result.Updates.Count -ne 1) { exit 12 }
    $update = $result.Updates.Item(0)
    if ($update.Identity.UpdateID -ne $updateId -or $update.Identity.RevisionNumber -ne $revision -or
        $update.Type -ne 2 -or $update.IsHidden -or $update.IsInstalled) { exit 12 }
    if ($update.BundledUpdates.Count -ne 0 -or ($update.InstallationBehavior.CanRequestUserInput -and -not $allowPrompt)) {
        exit 13
    }
    $installer = $session.CreateUpdateInstaller()
    if ($installer.IsBusy) { exit 14 }
    if ($installer.RebootRequiredBeforeInstallation) { exit 15 }
    if (-not $update.EulaAccepted) {
        if (-not $eulaDigest) { exit 16 }
        $terms = [string]$update.EulaText
        if ([string]::IsNullOrWhiteSpace($terms)) { exit 16 }
        $hasher = [Security.Cryptography.SHA256]::Create()
        try {
            $digest = [BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($terms))).Replace('-', '')
        } finally {
            $hasher.Dispose()
        }
        if ($digest -ne $eulaDigest) { exit 16 }
        $update.AcceptEula()
    }
    $queue = [Activator]::CreateInstance([Type]::GetTypeFromProgID('Microsoft.Update.UpdateColl'))
    [void]$queue.Add($update)
    if (-not $update.IsDownloaded) {
        $downloader = $session.CreateUpdateDownloader()
        $downloader.IsForced = $false
        $downloader.Updates = $queue
        $download = $downloader.Download()
        $downloadItem = $download.GetUpdateResult(0)
        if ($download.ResultCode -eq 5 -or $downloadItem.ResultCode -eq 5) { exit 17 }
        if ($download.ResultCode -ne 2 -or $downloadItem.ResultCode -ne 2 -or -not $update.IsDownloaded) {
            if ($downloadItem.HResult -lt 0) { exit $downloadItem.HResult }
            exit 18
        }
    }
    if ($installer.IsBusy) { exit 14 }
    if ($installer.RebootRequiredBeforeInstallation) { exit 15 }
    $installer.IsForced = $false
    $installer.AllowSourcePrompts = $false
    $installer.Updates = $queue
    $installation = $installer.Install()
    $item = $installation.GetUpdateResult(0)
    $reboot = $installation.RebootRequired -or $item.RebootRequired
    if ($installation.ResultCode -eq 2 -and $item.ResultCode -eq 2 -and $item.HResult -ge 0) {
        if ($reboot) { exit 10 }
        exit 0
    }
    if ($reboot) { exit 19 }
    if ($installation.ResultCode -eq 5 -or $item.ResultCode -eq 5) { exit 20 }
    if ($item.HResult -lt 0) { exit $item.HResult }
    exit 21
} catch {
    $code = $_.Exception.HResult
    if ($_.Exception.InnerException) {
        $code = $_.Exception.InnerException.HResult
    }
    if ($code -lt 0) { exit $code }
    exit 22
}
"""


def _run(command, *, timeout, encoding="utf-8"):
    return subprocess.run(
        command, check=True, capture_output=True, text=True, encoding=encoding,
        errors="replace", timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout


def _powershell_json(script, *, timeout):
    output = _run(
        [_POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        timeout=timeout,
    )
    return json.loads(output)


def _one_line(value):
    return " ".join(str(value or "").split())[:200]


def _nvidia_versions():
    executable = _SYSTEM32 / "nvidia-smi.exe"
    if not executable.is_file():
        executable = (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "NVIDIA Corporation/NVSMI/nvidia-smi.exe"
        )
    if not executable.is_file():
        return {}
    try:
        output = _run(
            [executable, "--query-gpu=name,driver_version", "--format=csv,noheader,nounits"], timeout=8,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    rows = [row for row in csv.reader(output.splitlines()) if len(row) == 2]
    return {_one_line(name): _one_line(version) for name, version in rows[:8]}


def _device_problems():
    # PnPUtil can query present devices on this Windows 11 host without elevation.
    output = _run(
        [_SYSTEM32 / "pnputil.exe", "/enum-devices", "/connected", "/problem", "/format", "csv"],
        timeout=8, encoding="oem",
    )
    devices = csv.DictReader(output.splitlines())
    if not {"InstanceId", "DeviceDescription", "ProblemCode"}.issubset(devices.fieldnames or []):
        raise ValueError("Unrecognized PnPUtil format.")
    problems = []
    for device in devices:
        if device.get("ProblemCode"):
            problems.append(f"{_one_line(device['DeviceDescription'])} — code {_one_line(device['ProblemCode'])}")
        elif device.get("InstanceId") and device.get("DeviceDescription"):
            status = _one_line(device.get("Status")) or "reported a problem"
            problems.append(f"{_one_line(device['DeviceDescription'])} — {status}")
    if not problems:
        return "Windows reported no device problems among connected devices."
    summary = ["Connected devices with reported problems"]
    summary.extend(f"• {problem}" for problem in problems[:8])
    if len(problems) > 8:
        summary.append(f"Plus {len(problems) - 8} more.")
    return "\n".join(summary)


def inspect_drivers():
    """Return the installed graphics driver versions and reported PnP issues."""
    if os.name != "nt":
        raise RuntimeError("Driver inspection is available on Windows.")
    nvidia = _nvidia_versions()
    try:
        graphics = _powershell_json(_DISPLAY_DRIVERS, timeout=8)
    except (OSError, ValueError, subprocess.SubprocessError):
        graphics = []
    windows = {
        _one_line(driver["DeviceName"]): _one_line(driver["DriverVersion"])
        for driver in graphics if driver["DeviceName"] and driver["DriverVersion"]
    }
    versions = []
    for name, version in nvidia.items():
        windows_version = windows.pop(name, None)
        detail = f" (Windows {windows_version})" if windows_version else ""
        versions.append(f"{name} — NVIDIA driver {version}{detail}")
    versions.extend(f"{name} — Windows driver {version}" for name, version in windows.items())
    try:
        health = _device_problems()
    except (OSError, ValueError, subprocess.SubprocessError):
        health = "Windows device status was unavailable."
    return "\n".join([
        "Installed graphics drivers",
        *(f"• {version}" for version in versions),
        *(["Driver versions were unavailable."] if not versions else []),
        "",
        health,
    ])


def list_driver_updates():
    """Return the applicable Windows Update candidates and their review metadata."""
    if os.name != "nt":
        raise RuntimeError("Windows Update is available on Windows.")
    try:
        report = _powershell_json(_SEARCH_DRIVERS, timeout=45)
    except subprocess.TimeoutExpired as error:
        message = "Windows Update took too long to return a driver list. Try checking again."
        raise RuntimeError(message) from error
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise RuntimeError("Windows Update could not check for drivers. Try checking again.") from error
    if report["result"] not in (2, 3):
        raise RuntimeError("Windows Update could not finish the driver search. Try checking again.")
    return DriverUpdateScan(
        updates=tuple(
            DriverUpdate(
                update_id=str(UUID(candidate["update_id"])),
                revision=candidate["revision"],
                title=_one_line(candidate["title"]) or "Unnamed driver update",
                provider=_one_line(candidate["provider"]),
                driver_class=_one_line(candidate["driver_class"]),
                hardware_id=_one_line(candidate["hardware_id"]),
                driver_date=_one_line(candidate["driver_date"]),
                download_bytes=candidate["download_bytes"],
                eula_text=candidate["eula_text"],
                can_install=candidate["can_install"],
                may_request_input=candidate["may_request_input"],
            )
            for candidate in report["updates"]
        ),
        count=report["count"],
        complete=report["result"] == 2,
    )


def find_driver_updates():
    return list_driver_updates().summary()


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIcon", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def _elevated_powershell(script):
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    shell = ctypes.WinDLL("shell32.dll", use_last_error=True)
    ole = ctypes.WinDLL("ole32.dll")
    kernel.GetSystemDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    kernel.GetSystemDirectoryW.restype = wintypes.UINT
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    shell.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    shell.ShellExecuteExW.restype = wintypes.BOOL
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole.CoInitializeEx.restype = ctypes.c_long
    ole.CoUninitialize.argtypes = []
    ole.CoUninitialize.restype = None

    buffer = ctypes.create_unicode_buffer(32768)
    system_length = kernel.GetSystemDirectoryW(buffer, len(buffer))
    if not 0 < system_length < len(buffer):
        raise OSError("Could not locate Windows' system directory.")
    powershell = Path(buffer.value) / "WindowsPowerShell/v1.0/powershell.exe"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    # NOCLOSEPROCESS, NOASYNC, FLAG_NO_UI. The last flag retains the UAC prompt.
    info.fMask = 0x40 | 0x100 | 0x400
    info.lpVerb = "runas"
    info.lpFile = str(powershell)
    info.lpParameters = f"-NoLogo -NoProfile -NonInteractive -EncodedCommand {encoded}"
    info.lpDirectory = buffer.value
    info.nShow = 0

    initialized = ole.CoInitializeEx(None, 2 | 4)
    if initialized < 0 and initialized != -2147417850:  # RPC_E_CHANGED_MODE
        raise OSError("Could not initialize the Windows shell.")
    try:
        if not shell.ShellExecuteExW(ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not info.hProcess:
            raise OSError("Windows did not return an installer process.")
        try:
            if kernel.WaitForSingleObject(info.hProcess, 0xFFFFFFFF) != 0:
                raise ctypes.WinError(ctypes.get_last_error())
            result = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(result)):
                raise ctypes.WinError(ctypes.get_last_error())
            return result.value
        finally:
            kernel.CloseHandle(info.hProcess)
    finally:
        if initialized >= 0:
            ole.CoUninitialize()


_INSTALL_ERRORS = {
    11: "Windows Update could not finish rechecking the package.",
    12: "The reviewed driver revision is no longer offered. Check for updates again.",
    13: "The driver now includes another update or may show a prompt that was not in the review. Check again.",
    14: "Windows is already installing or removing an update. Try again when it finishes.",
    15: "Windows requires a restart before installing this driver.",
    16: "The required license terms have changed or were not accepted. Review the update again.",
    17: "Windows Update canceled the driver download.",
    18: "Windows Update did not finish downloading this driver.",
    19: "Windows reported an incomplete installation and requires a restart.",
    20: "Windows Update canceled the driver installation.",
    21: "Windows Update did not report a successful driver installation.",
    22: "Windows could not finish the driver operation.",
    0x80070005: "Windows denied access to the driver operation.",
    0x80240016: "Windows is already installing an update or needs a restart.",
}


def install_driver(update, *, accept_eula=False):
    """Recheck and install one reviewed driver using Windows administrator consent."""
    if os.name != "nt":
        raise RuntimeError("Driver installation is available on Windows.")
    if not isinstance(update, DriverUpdate):
        raise RuntimeError("Review the package details before installing the driver.")
    if not update.can_install:
        raise RuntimeError("Maeve cannot install this package through Windows Update.")
    try:
        update_id = str(UUID(update.update_id))
        if type(update.revision) is not int or not 0 < update.revision <= 2147483647:
            raise ValueError("Invalid driver revision.")
    except (AttributeError, TypeError, ValueError) as error:
        raise RuntimeError("The reviewed package identity is invalid. Check for updates again.") from error
    if update.eula_text and not accept_eula:
        raise RuntimeError("Review and accept the driver license terms before installing.")
    digest = sha256(update.eula_text.encode("utf-8")).hexdigest() if update.eula_text else ""
    allow_prompt = "$true" if update.may_request_input else "$false"
    script = (
        f"$updateId = '{update_id}'\n$revision = {update.revision}\n$eulaDigest = '{digest}'\n"
        f"$allowPrompt = {allow_prompt}\n{_INSTALL_DRIVER}"
    )
    try:
        code = _elevated_powershell(script)
    except OSError as error:
        if getattr(error, "winerror", None) == 1223:
            raise RuntimeError("Windows administrator approval was canceled.") from error
        raise RuntimeError("Maeve could not verify the elevated driver operation's result.") from error
    if code in (0, 10):
        result = f"Windows Update reported that this driver installed successfully.\n{update.title}"
        if code == 10:
            result += "\nRestart Windows when you’re ready to complete the installation."
        return result
    raise RuntimeError(_INSTALL_ERRORS.get(code, f"Windows Update did not finish installing this driver (0x{code:08X})."))


def open_driver_update_settings():
    """Open the Windows Optional updates page using a fixed Settings URI."""
    if os.name != "nt":
        raise RuntimeError("Windows Update settings are available on Windows.")
    try:
        os.startfile(_OPTIONAL_UPDATES)
    except OSError as error:
        raise RuntimeError("Windows could not open the Optional updates page from Maeve.") from error
    return "Opened Windows Update → Optional updates."

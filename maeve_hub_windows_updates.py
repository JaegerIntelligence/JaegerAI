"""Review and install Windows software updates through Windows Update Agent."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
from hashlib import sha256
import os
import subprocess
from uuid import UUID

from maeve_driver_actions import _elevated_powershell, _one_line, _powershell_json


@dataclass(frozen=True)
class WindowsUpdate:
    update_id: str
    revision: int
    title: str
    publisher: str
    classifications: tuple[str, ...]
    download_bytes: int
    terms: tuple[str, ...]
    may_request_input: bool
    blocked_reason: str = ""
    bundle_titles: tuple[str, ...] = ()
    bundle_fingerprint: str = ""
    kb_articles: tuple[str, ...] = ()
    already_downloaded: bool = False

    @property
    def can_install(self):
        return not self.blocked_reason


@dataclass(frozen=True)
class WindowsUpdateScan:
    updates: tuple[WindowsUpdate, ...]
    count: int
    complete: bool

    def summary(self):
        found = "one software update" if self.count == 1 else f"{self.count} software updates"
        lines = [f"The configured Windows Update catalog returned {found}."]
        if not self.complete:
            lines.append("Windows Update reported an incomplete scan. Check again for a complete list.")
        return " ".join(lines)


# Use the same package manifest for review and revalidation. WUA selects the
# applicable parts of this offer. The Hub never installs a child separately.
_MANIFEST = r"""
function Get-TextDigest([string]$text) {
    $digest = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes($text)
        return [BitConverter]::ToString($digest.ComputeHash($bytes)).Replace('-', '').ToLowerInvariant()
    } finally {
        $digest.Dispose()
    }
}

function Get-PackageManifest($package) {
    $nodes = [Collections.Generic.List[object]]::new()
    $ids = [Collections.Generic.List[string]]::new()
    $terms = [Collections.Generic.Dictionary[string,string]]::new()
    $licenseTargets = [Collections.Generic.List[object]]::new()
    $mayPrompt = $false
    $termsLength = 0
    $pending = [Collections.Generic.Stack[object]]::new()
    $pending.Push($package)
    while ($pending.Count -gt 0) {
        if ($nodes.Count -ge 4096) {
            throw 'Windows Update returned a bundle too large to review.'
        }
        $part = $pending.Pop()
        $nodes.Add($part)
        $partId = ([guid]$part.Identity.UpdateID).ToString('D')
        $children = $part.BundledUpdates
        $ids.Add("$partId/$([int]$part.Identity.RevisionNumber)/$($children.Count)")
        for ($index = $children.Count - 1; $index -ge 0; $index--) {
            $pending.Push($children.Item($index))
        }
        if ($part.InstallationBehavior.CanRequestUserInput) {
            $mayPrompt = $true
        }
        if (-not $part.EulaAccepted) {
            $license = [string]$part.EulaText
            if ([string]::IsNullOrWhiteSpace($license)) {
                throw 'Windows Update could not provide all required license terms.'
            }
            $licenseHash = Get-TextDigest $license
            if (-not $terms.ContainsKey($licenseHash)) {
                $termsLength += $license.Length
                if ($termsLength -gt 200000) {
                    throw 'Windows Update returned more license text than the review can display.'
                }
                $terms.Add($licenseHash, $license)
            }
            $licenseTargets.Add($part)
        }
    }
    $licenseHashes = [string[]]@($terms.Keys)
    [Array]::Sort($licenseHashes, [StringComparer]::Ordinal)
    @{
        nodes = $nodes
        fingerprint = Get-TextDigest ([string]::Join('@', $ids))
        terms = [string[]]@(foreach ($hash in $licenseHashes) { $terms[$hash] })
        license_digest = [string]::Join('@', $licenseHashes)
        license_targets = $licenseTargets
        may_request_input = $mayPrompt
    }
}
"""

_SESSION = r"""
$session = [Activator]::CreateInstance([Type]::GetTypeFromProgID('Microsoft.Update.Session'))
$session.ClientApplicationID = 'Maeve Hub'
$searcher = $session.CreateUpdateSearcher()
$searcher.Online = $true
"""

_SCAN = _MANIFEST + _SESSION + r"""
$result = $searcher.Search("IsInstalled = 0 AND IsHidden = 0 AND Type = 'Software'")
$updates = @(
    foreach ($update in $result.Updates) {
        $block = ''
        try {
            $manifest = Get-PackageManifest $update
        } catch {
            $manifest = $null
            $block = [string]$_.Exception.Message
        }
        $classifications = @(
            foreach ($category in $update.Categories) {
                if ($category.Type -eq 'UpdateClassification') {
                    [string]$category.Name
                }
            }
        )
        $components = @(
            if ($manifest) {
                for ($index = 1; $index -lt $manifest.nodes.Count; $index++) {
                    [string]$manifest.nodes[$index].Title
                }
            }
        )
        @{
            update_id = [string]$update.Identity.UpdateID
            revision = [int]$update.Identity.RevisionNumber
            title = [string]$update.Title
            classifications = $classifications
            download_bytes = [long]$update.MaxDownloadSize
            terms = @(if ($manifest) { $manifest.terms })
            may_request_input = [bool]($manifest -and $manifest.may_request_input)
            bundle_titles = $components
            bundle_fingerprint = if ($manifest) { $manifest.fingerprint } else { '' }
            kb_articles = @($update.KBArticleIDs)
            already_downloaded = [bool]$update.IsDownloaded
            blocked_reason = $block
        }
    }
)
ConvertTo-Json -Depth 5 -Compress -InputObject @{
    result = [int]$result.ResultCode
    count = [int]$result.Updates.Count
    updates = $updates
}
"""

_INSTALL = r"""
$ErrorActionPreference = 'Stop'
$PSModuleAutoLoadingPreference = 'None'
""" + _MANIFEST + "try {\n" + _SESSION + r"""
    $result = $searcher.Search("IsInstalled = 0 AND IsHidden = 0 AND Type = 'Software' AND UpdateID = '$updateId' AND RevisionNumber = $revision")
    if ($result.ResultCode -ne 2) { exit 11 }
    if ($result.Updates.Count -ne 1) { exit 12 }
    $update = $result.Updates.Item(0)
    if ($update.Identity.UpdateID -ne $updateId -or $update.Identity.RevisionNumber -ne $revision -or
        $update.Type -ne 1 -or $update.IsHidden -or $update.IsInstalled) { exit 12 }
    try {
        $manifest = Get-PackageManifest $update
    } catch {
        exit 16
    }
    if ($manifest.fingerprint -cne $bundleFingerprint -or ($manifest.may_request_input -and -not $mayPrompt) -or
        [long]$update.MaxDownloadSize -gt $reviewedSize) {
        exit 13
    }
    if ($manifest.license_targets.Count -gt 0 -and
        (Get-TextDigest $manifest.license_digest) -cne $reviewedLicenseDigest) {
        exit 16
    }
    $installer = $session.CreateUpdateInstaller()
    if ($installer.IsBusy) { exit 14 }
    if ($installer.RebootRequiredBeforeInstallation) { exit 15 }
    foreach ($part in $manifest.license_targets) {
        $part.AcceptEula()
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

_INSTALL_ERRORS = {
    11: "Windows Update could not finish rechecking the package.",
    12: "The reviewed update revision is no longer offered. Check for updates again.",
    13: "The update package changed after review. Check for updates again.",
    14: "Windows is already installing or removing an update. Try again when it finishes.",
    15: "Windows requires a restart before installing this update.",
    16: "The required license terms could not be verified. Check for updates again.",
    17: "Windows Update canceled the download.",
    18: "Windows Update did not finish downloading the package.",
    19: "Windows reported an incomplete installation and requires a restart.",
    20: "Windows Update canceled the installation.",
    21: "Windows Update did not report a successful installation.",
    22: "Windows could not finish the update operation.",
    0x80070005: "Windows denied access to the update operation.",
    0x80240016: "Windows is already installing an update or needs a restart.",
}


def _as_strings(value):
    # PowerShell emits a scalar when an expression writes just one array item.
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("Unexpected Windows Update catalog metadata.")
    return tuple(value)


def _review_package(candidate):
    return WindowsUpdate(
        update_id=str(UUID(candidate["update_id"])),
        revision=int(candidate["revision"]),
        title=_one_line(candidate["title"]) or "Unnamed software update",
        publisher="Windows Update",
        classifications=_as_strings(candidate["classifications"]),
        download_bytes=int(candidate["download_bytes"]),
        terms=_as_strings(candidate["terms"]),
        may_request_input=bool(candidate["may_request_input"]),
        blocked_reason=_one_line(candidate["blocked_reason"]),
        bundle_titles=_as_strings(candidate["bundle_titles"]),
        bundle_fingerprint=candidate["bundle_fingerprint"],
        kb_articles=_as_strings(candidate["kb_articles"]),
        already_downloaded=bool(candidate["already_downloaded"]),
    )


def list_windows_updates():
    """Return the applicable software offers from the configured Windows Update source."""
    if os.name != "nt":
        raise RuntimeError("Windows Update is available on Windows.")
    try:
        report = _powershell_json(_SCAN, timeout=90)
        return_code = report["result"]
        if return_code not in (2, 3):
            raise RuntimeError("Windows Update could not finish the software search. Check again.")
        return WindowsUpdateScan(
            updates=tuple(_review_package(item) for item in report["updates"]),
            count=int(report["count"]),
            complete=return_code == 2,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Windows Update took too long to return software updates. Check again.") from error
    except (AttributeError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        raise RuntimeError("Windows Update could not check for software updates. Check again.") from error


def install_windows_update(update, *, accept_eula=False):
    """Install one reviewed Windows software offer without restarting the computer."""
    if os.name != "nt":
        raise RuntimeError("Windows update installation is available on Windows.")
    if not isinstance(update, WindowsUpdate) or not update.can_install:
        raise RuntimeError("Review an available Windows update before installing.")
    if update.terms and not accept_eula:
        raise RuntimeError("Review and accept the update's license terms before installing.")
    try:
        update_id = UUID(update.update_id)
        fingerprint = update.bundle_fingerprint
        if len(fingerprint) != 64 or any(digit not in "0123456789abcdef" for digit in fingerprint):
            raise ValueError("Invalid reviewed package fingerprint.")
        if type(update.revision) is not int or not 0 < update.revision <= 2147483647:
            raise ValueError("Invalid reviewed update revision.")
        if type(update.download_bytes) is not int or not 0 <= update.download_bytes <= 9223372036854775807:
            raise ValueError("Invalid reviewed download size.")
    except (AttributeError, TypeError, ValueError) as error:
        raise RuntimeError("The reviewed package identity is invalid. Check for updates again.") from error
    license_hashes = sorted({sha256(license.encode("utf-8")).hexdigest() for license in update.terms})
    license_digest = sha256("@".join(license_hashes).encode("ascii")).hexdigest() if license_hashes else ""
    may_prompt = "$true" if update.may_request_input else "$false"
    script = (
        f"$updateId = '{update_id}'\n$revision = {update.revision}\n$bundleFingerprint = '{fingerprint}'\n"
        f"$reviewedLicenseDigest = '{license_digest}'\n$reviewedSize = [long]{update.download_bytes}\n"
        f"$mayPrompt = {may_prompt}\n{_INSTALL}"
    )
    try:
        code = _elevated_powershell(script)
    except OSError as error:
        if getattr(error, "winerror", None) == 1223:
            raise RuntimeError("Windows administrator approval was canceled.") from error
        raise RuntimeError("The Hub could not verify the elevated Windows Update result.") from error
    if code in (0, 10):
        result = f"Windows Update reported a successful installation.\n{update.title}"
        if code == 10:
            result += "\nRestart Windows when you are ready to complete the installation."
        return result
    raise RuntimeError(_INSTALL_ERRORS.get(code, f"Windows Update did not finish installing (0x{code:08X})."))

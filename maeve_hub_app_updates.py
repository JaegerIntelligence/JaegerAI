"""Review and install available application updates from the WinGet community catalog."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from collections import Counter
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess


SOURCE = "winget"
CATALOG_URL = "https://cdn.winget.microsoft.com/cache"
CATALOG_ID = "Microsoft.Winget.Source_8wekyb3d8bbwe"
PACKAGE_ID = r"[A-Za-z0-9][A-Za-z0-9._+\-]{0,254}"
VERSION = r"[A-Za-z0-9][A-Za-z0-9._+!~^\-]{0,127}"
ROW = re.compile(rf"(?P<title>.+?) +(?P<package>{PACKAGE_ID}) +"
                 rf"(?P<installed>(?:[<>]=? +)?{VERSION}) +(?P<available>{VERSION})")
TABLE_SEPARATOR = re.compile(r"-{20,}")
NO_PACKAGES = {0x8A150014, 0x8A15002B}
RESTART_TO_FINISH = {3010, 0x8A150109}
INSTALL_ERRORS = {
    1223: "Installation was canceled.",
    0x800704C7: "Installation was canceled.",
    0xC000013A: "The WinGet window was closed before it reported an installation result.",
    0x8A150005: "WinGet canceled the operation.",
    0x8A150008: "WinGet could not download the installer.",
    0x8A150010: "WinGet found no installer for this PC.",
    0x8A150011: "The downloaded installer failed WinGet's hash check.",
    0x8A150014: "The reviewed package is no longer installed or offered.",
    0x8A150016: "WinGet found more than one matching package. Refresh the list and check the installed copies.",
    0x8A150019: "This installer requires Windows administrator approval.",
    0x8A15002B: "The reviewed version no longer applies. Refresh the list.",
    0x8A150041: "The package license terms were not accepted.",
    0x8A150046: "The source terms were not accepted.",
    0x8A15004F: "The reviewed update is no longer newer than the installed version.",
    0x8A150101: "The application is in use. Close it before trying again.",
    0x8A15010A: "Windows requires a restart before this application can be updated.",
    0x8A15010B: "WinGet reported that the installer initiated a restart.",
    0x8A15010C: "The application installer was canceled.",
    0x8A15010F: "Windows policy blocked the installer.",
}


@dataclass(frozen=True)
class AppUpdate:
    package_id: str
    title: str
    installed_version: str
    available_version: str
    source: str = SOURCE
    can_install: bool = True


@dataclass(frozen=True)
class AppUpdateScan:
    updates: tuple[AppUpdate, ...]
    amount_skipped: int = 0

    def summary(self):
        count = len(self.updates)
        result = f"WinGet found {count} application update{'s' if count != 1 else ''}."
        if self.amount_skipped:
            result += f" {self.amount_skipped} entries could not be matched to exact packages."
        return result + (" Checks the WinGet community catalog. Microsoft Store apps and apps using "
                         "independent update services are outside this scan.")


def _winget_path():
    if os.name != "nt" or not (local_app_data := os.environ.get("LOCALAPPDATA")):
        raise RuntimeError("Application updates require WinGet from Windows App Installer.")
    return Path(local_app_data) / "Microsoft/WindowsApps/winget.exe"


def _query(*arguments):
    try:
        return subprocess.run(
            [str(_winget_path()), *arguments, "--disable-interactivity"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=45, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("WinGet took too long to check for updates. Try again later.") from error
    except OSError as error:
        raise RuntimeError("WinGet could not start. Check that Windows App Installer is installed and enabled.") from error


def _verify_source():
    result = _query("source", "export", "--name", SOURCE)
    try:
        catalog = json.loads(result.stdout)
        if (result.returncode or catalog["Name"] != SOURCE or catalog["Arg"].rstrip("/") != CATALOG_URL
                or catalog["Identifier"] != CATALOG_ID or catalog["Type"] != "Microsoft.PreIndexed.Package"
                or "Trusted" not in catalog["TrustLevel"]):
            raise ValueError("Unexpected source configuration")
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise RuntimeError("WinGet's default community catalog is unavailable or configured differently.") from error


def _parse_list(output):
    # WinGet's list command has no structured output on the bundled Windows host.
    # A source-specific query omits the Source column. Read tokens from the right
    # because package titles can contain spaces and console column widths vary.
    rows = []
    skipped = 0
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if TABLE_SEPARATOR.fullmatch(line.strip()):
            break
    else:
        raise RuntimeError("WinGet returned an unrecognized update list.")
    for line in lines[index + 1:]:
        if not line.strip():
            continue
        if re.match(r"^\d+ (?:upgrade|package)", line.strip()):
            # Totals and reminders can look like candidate data when split into words.
            continue
        match = ROW.fullmatch(line.strip())
        if match is None:
            skipped += 1
            continue
        title, package_id, installed, available = match.groups()
        if installed.casefold() == "unknown" or available.casefold() == "unknown" or installed == available:
            skipped += 1
            continue
        rows.append(AppUpdate(package_id, title.strip(), installed, available))
    occurrence = Counter(item.package_id.casefold() for item in rows)
    unique = tuple(item for item in rows if occurrence[item.package_id.casefold()] == 1)
    return AppUpdateScan(unique, skipped + len(rows) - len(unique))


def _scan(*selector):
    result = _query("list", "--upgrade-available", "--source", SOURCE, *selector)
    code = result.returncode & 0xFFFFFFFF
    if code in NO_PACKAGES:
        return AppUpdateScan(())
    if code:
        raise RuntimeError(f"WinGet could not check the community catalog (0x{code:08X}).")
    if result.stdout.strip() in ("", "No installed package found matching input criteria."):
        return AppUpdateScan(())
    return _parse_list(result.stdout)


def list_app_updates():
    _verify_source()
    return _scan()


def install_app_update(update):
    """Recheck the reviewed selection and run one exact interactive WinGet upgrade."""
    if (not isinstance(update, AppUpdate) or not update.can_install or update.source != SOURCE
            or not re.fullmatch(PACKAGE_ID, update.package_id)
            or not re.fullmatch(VERSION, update.available_version)):
        raise RuntimeError("The reviewed WinGet package selection is invalid. Refresh the update list.")
    _verify_source()
    selector = ("--id", update.package_id, "--exact")
    matches = _scan(*selector).updates
    if (len(matches) != 1
            or (matches[0].package_id, matches[0].installed_version, matches[0].available_version)
            != (update.package_id, update.installed_version, update.available_version)):
        raise RuntimeError("The installed or available package version changed. Refresh and review it again.")
    _verify_source()
    try:
        result = subprocess.run(
            [str(_winget_path()), "upgrade", *selector, "--source", SOURCE, "--version",
             update.available_version, "--interactive"],
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )
    except OSError as error:
        raise RuntimeError("Windows could not open the WinGet installer.") from error
    code = result.returncode & 0xFFFFFFFF
    if code in RESTART_TO_FINISH:
        return f"WinGet updated {update.title} to {update.available_version}. Restart Windows when ready."
    if code:
        raise RuntimeError(INSTALL_ERRORS.get(code, f"WinGet reported an installation error (0x{code:08X})."))
    return f"WinGet reported that {update.title} updated to {update.available_version}."

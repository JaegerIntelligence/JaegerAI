"""Register Maeve Hub in the current Windows user's Startup folder."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parent
HUB = ROOT / "maeve_hub.py"
SHORTCUT_NAME = "Maeve Hub.lnk"
DESCRIPTION = "Maeve Hub dashboard at Windows sign-in"


def _powershell(script, **parameters):
    if os.name != "nt":
        raise RuntimeError("Maeve Hub's automatic launch is available on Windows.")
    powershell = (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    environment = dict(os.environ, **{f"MAEVE_STARTUP_{key}": str(value) for key, value in parameters.items()})
    try:
        result = subprocess.run(
            [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
             "$ErrorActionPreference = 'Stop'\n[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)\n" + script],
            env=environment, capture_output=True, text=True, encoding="utf-8",
            timeout=10, creationflags=subprocess.CREATE_NO_WINDOW, check=True,
        )
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or "Windows PowerShell reported an error.").splitlines()[0]
        raise RuntimeError(f"Windows could not configure Maeve Hub startup. {detail}") from error
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError("Could not access Windows' startup shortcut tools.") from error
    return result.stdout.strip()


def _startup_folder():
    location = _powershell("[Environment]::GetFolderPath('Startup')")
    if not location:
        raise RuntimeError("Windows did not return a Startup folder for this account.")
    return Path(location)


def _pythonw():
    runtimes = ROOT.glob("ai-toolkit/.uv/python/cpython-3.12.*-windows-x86_64-none/pythonw.exe")
    for target in sorted(runtimes):
        if target.is_file():
            return target
    raise RuntimeError("Maeve Hub's bundled Windows Python launcher could not be found.")


def _arguments():
    return f'-X utf8 -B "{HUB}"'


def _shortcut_stamp(path):
    """Check a shortcut's ownership and return a stamp for collision detection."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise RuntimeError(f"Could not check the startup entry {path.name}.") from error
    if not stat.S_ISREG(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise RuntimeError(f"Another startup entry already uses {path.name}.")

    result = _powershell(
        """
        $link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:MAEVE_STARTUP_LINK)
        @{ target = $link.TargetPath; arguments = $link.Arguments; description = $link.Description;
           working_directory = $link.WorkingDirectory } | ConvertTo-Json -Compress
        """,
        LINK=path,
    )
    try:
        link = json.loads(result)
        target = Path(link["target"])
        runtime_directory = ROOT / "ai-toolkit/.uv/python"
        owned = (
            link["description"] == DESCRIPTION
            and link["arguments"] == _arguments()
            and Path(link["working_directory"]) == ROOT
            and target.name.casefold() == "pythonw.exe"
            and target.parent.parent == runtime_directory
            and target.parent.name.casefold().startswith("cpython-3.12.")
            and target.parent.name.casefold().endswith("-windows-x86_64-none")
        )
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError(f"Could not read the existing startup entry {path.name}.") from error
    if not owned:
        raise RuntimeError(f"Another startup entry already uses {path.name}.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def startup_enabled():
    """Report whether the current user has a Maeve Hub Startup shortcut."""
    return _shortcut_stamp(_startup_folder() / SHORTCUT_NAME) is not None


def set_startup_enabled(enabled):
    """Create or remove only this installation's startup shortcut."""
    folder = _startup_folder()
    path = folder / SHORTCUT_NAME
    stamp = _shortcut_stamp(path)
    try:
        if not enabled:
            if stamp:
                current = _shortcut_stamp(path)
                if current == stamp:
                    path.unlink()
                elif current is not None:
                    raise RuntimeError(f"The startup entry {path.name} changed before it could be removed.")
            return
        if stamp:
            return
        if not HUB.is_file():
            raise RuntimeError("Could not locate the Maeve Hub dashboard.")
        target = _pythonw()
        # A subfolder keeps the staging link outside the Startup folder's program list.
        with TemporaryDirectory(prefix=".maeve-hub-", dir=folder) as stage:
            candidate = Path(stage) / SHORTCUT_NAME
            _powershell(
                """
                $link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:MAEVE_STARTUP_LINK)
                $link.TargetPath = $env:MAEVE_STARTUP_TARGET
                $link.Arguments = $env:MAEVE_STARTUP_ARGUMENTS
                $link.WorkingDirectory = $env:MAEVE_STARTUP_DIRECTORY
                $link.Description = $env:MAEVE_STARTUP_DESCRIPTION
                $link.IconLocation = $env:MAEVE_STARTUP_ICON
                $link.WindowStyle = 1
                $link.Save()
                """,
                LINK=candidate, TARGET=target, ARGUMENTS=_arguments(), DIRECTORY=ROOT,
                DESCRIPTION=DESCRIPTION, ICON=f"{ROOT / 'assets' / 'maeve-hub-startup.ico'},0"  # Maeve's portrait icon; her own app uses the core,
            )
            if not _shortcut_stamp(candidate):
                raise RuntimeError("Windows did not create the Maeve Hub startup shortcut.")
            candidate.rename(path)  # Windows rename cannot overwrite a racing startup entry.
    except FileExistsError as error:
        raise RuntimeError(f"Another startup entry already uses {path.name}.") from error
    except OSError as error:
        raise RuntimeError(f"Could not update the Maeve Hub shortcut in {folder}.") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enable", "disable", "status"))
    action = parser.parse_args().action
    try:
        if action != "status":
            set_startup_enabled(action == "enable")
        print("Maeve Hub Startup shortcut is registered." if startup_enabled()
              else "Maeve Hub Startup shortcut is absent.")
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

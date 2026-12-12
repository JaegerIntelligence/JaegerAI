"""Inventory Maeve software and review the supported Ollama engine upgrade."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from dataclasses import dataclass
from pathlib import Path
import re
import tomllib

from maeve_hub_app_updates import AppUpdate, _query, _scan, _verify_source, install_app_update
from maeve_ollama import bundled_executable


ROOT = Path(__file__).resolve().parent
OLLAMA_ID = "Ollama.Ollama"
OLLAMA_SELECTOR = ("--id", OLLAMA_ID, "--exact", "--source", "winget")
STABLE_VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"


@dataclass(frozen=True)
class SoftwareUpdate:
    title: str
    source: str
    version: str
    details: tuple[str, ...]
    can_install: bool = False
    package: AppUpdate | None = None
    installer_sha256: str = ""


def _field(output, prefix):
    values = [line.strip().removeprefix(prefix).strip()
              for line in output.splitlines() if line.strip().startswith(prefix)]
    return values[0] if len(values) == 1 else ""


def _show_installer(version):
    response = _query("show", *OLLAMA_SELECTOR, "--version", version)
    url = f"https://github.com/ollama/ollama/releases/download/v{version}/OllamaSetup.exe"
    sha256 = _field(response.stdout, "Installer SHA256:")
    if (response.returncode or _field(response.stdout, "Version:") != version
            or _field(response.stdout, "Publisher:") != "Ollama"
            or _field(response.stdout, "Installer Url:") != url
            or not re.fullmatch(r"[0-9a-fA-F]{64}", sha256)):
        raise RuntimeError("WinGet could not verify the publisher and installer for the exact Ollama version.")
    return sha256.casefold()


def _ollama_row():
    if bundled_executable():
        return SoftwareUpdate("Ollama engine", "Project bundle", "Bundled", (
            "This copy runs from Maeve's install folder with its own model store.",
            "A new Maeve package is needed to upgrade the bundled engine.",
        ))
    _verify_source()
    response = _query("list", *OLLAMA_SELECTOR)
    if "No installed package found matching input criteria." in response.stdout:
        return SoftwareUpdate("Ollama engine", "WinGet", "Unmatched", (
            "WinGet did not match the installed Ollama engine to its catalog. Only matched installations can be updated here.",
        ))
    installed = re.findall(rf" +Ollama\.Ollama +({STABLE_VERSION}) *(?:\r)?$", response.stdout,
                           flags=re.MULTILINE)
    if response.returncode or len(installed) != 1:
        raise RuntimeError("WinGet could not verify the current Ollama installation.")
    installed, = installed
    candidates = _scan("--id", OLLAMA_ID, "--exact").updates
    if not candidates:
        return SoftwareUpdate("Ollama engine", "WinGet", installed, (
            "WinGet has no available update for this installation.",
            "This engine powers Maeve’s local chat and code drafts.",
        ))
    if len(candidates) != 1:
        raise RuntimeError("WinGet returned more than one Ollama offer.")
    update, = candidates
    if (update.package_id != OLLAMA_ID or update.installed_version != installed
            or not re.fullmatch(STABLE_VERSION, update.available_version)):
        raise RuntimeError("WinGet did not return a matching stable Ollama update.")
    digest = _show_installer(update.available_version)
    return SoftwareUpdate("Ollama engine", "WinGet", f"{installed} → {update.available_version}", (
        f"Installed {installed}. Available {update.available_version}.",
        "Publisher Ollama · WinGet package Ollama.Ollama",
        f"Publisher release https://github.com/ollama/ollama/releases/tag/v{update.available_version}",
        f"WinGet installer SHA-256 {digest}",
        "Close MaeveAI and finish any local model jobs before updating the engine.",
    ), True, update, digest)


def list_maeve_software_updates():
    app = SoftwareUpdate("MaeveAI and Maeve Hub", "Local source", "Local build", (
        "This project has no configured release channel for the application.",
        "Use Hub Home → Code review to review and apply supported local code changes.",
    ))
    comfy_version = "Unknown"
    manifest = ROOT / "runtime/krea2/ComfyUI_windows_portable/ComfyUI/pyproject.toml"
    try:
        with manifest.open("rb") as handle:
            version = tomllib.load(handle).get("project", {}).get("version")
        if isinstance(version, str) and re.fullmatch(STABLE_VERSION, version):
            comfy_version = version
    except (OSError, ValueError):
        pass
    comfy = SoftwareUpdate("ComfyUI runtime", "Project bundle", comfy_version, (
        "The bundled image and video workflows use pinned dependencies and model files.",
        "Automatic upgrades are unavailable for this bundle.",
    ))
    try:
        engine = _ollama_row()
    except RuntimeError as error:
        engine = SoftwareUpdate("Ollama engine", "WinGet", "Check unavailable", (str(error),))
    return app, engine, comfy


def install_maeve_software_update(row):
    """Recheck the approved provider version and installer before running WinGet."""
    if (not isinstance(row, SoftwareUpdate) or not row.can_install
            or row.package is None or row.package.package_id != OLLAMA_ID):
        raise ValueError("Select an available Ollama update.")
    from maeve import inference_slot

    with inference_slot():
        if _ollama_row() != row:
            raise RuntimeError("The Ollama offer changed. Refresh Updates and review it again.")
        return install_app_update(row.package)

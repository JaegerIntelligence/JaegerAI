"""Speak and transcribe locally using the installed Windows speech engines."""

import json
from pathlib import Path
import subprocess

SCRIPT = Path(__file__).with_suffix(".ps1")


def speech_request(action, *, text=None, wave_path=None, timeout):
    payload = json.dumps({
        "action": action,
        "text": text,
        "wave_path": str(wave_path.resolve()) if wave_path else None,
    })
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", SCRIPT.read_text(encoding="utf-8")]
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        try:
            output, error = process.communicate(payload, timeout=timeout)
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            process.kill()
            process.communicate()
            raise
        if process.returncode:
            raise RuntimeError(error.strip() or "The Windows speech engine failed.")
    return output.strip()


def speak(text):
    speech_request("speak", text=text, timeout=180)


def listen():
    return speech_request("listen", timeout=45)

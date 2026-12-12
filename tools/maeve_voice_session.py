"""Turn boundaries and profile preferences for the local voice conversation."""

import re
from time import monotonic


DEFAULT_ENDPOINT_MS = 900
ENDPOINTS = (650, DEFAULT_ENDPOINT_MS, 1300)
DELIVERY = {
    "neutral": (1.0, None),
    "playful": (1.03, 0.35),
    "affectionate": (0.98, 0.28),
    "excited": (1.05, 0.36),
    "thoughtful": (0.95, 0.27),
    "comforting": (0.98, 0.25),
}
_WAKE = re.compile(r"^\s*(?:hey|hi|hello)[\s,]+(?:maeve|mave|mayve)\b[\s,.!?:;-]*", re.I)


def wake_message(transcript):
    """Return the words after the wake phrase, or None for ordinary speech."""
    match = _WAKE.match(transcript)
    return transcript[match.end():].strip() if match else None


def preferences(db):
    values = dict(db.execute("SELECT name, value FROM settings WHERE name IN ("
                             "'voice_input', 'voice_endpoint_ms', 'voice_output', 'voice_volume', "
                             "'voice_headphones', 'voice_preview')"))
    endpoint = next((value for value in ENDPOINTS if str(value) == values.get("voice_endpoint_ms")),
                    DEFAULT_ENDPOINT_MS)
    volume = values.get("voice_volume", "100")
    volume = int(volume) if volume.isascii() and volume.isdigit() and len(volume) <= 3 else 100
    return (values.get("voice_input", ""), endpoint, values.get("voice_output", ""), min(volume, 100),
            values.get("voice_headphones") == "on", values.get("voice_preview") == "on")


def save_preferences(db, device, endpoint_ms, output="", volume=100, headphones=False, preview=False):
    if not isinstance(device, str) or len(device) > 250 or endpoint_ms not in ENDPOINTS:
        raise ValueError("Choose a microphone and a listed pause length.")
    if not isinstance(output, str) or len(output) > 250 or type(volume) is not int or not 0 <= volume <= 100:
        raise ValueError("Choose an audio output and a volume from 0 to 100.")
    with db:
        db.executemany("INSERT INTO settings(name, value) VALUES (?, ?) "
                       "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                       (("voice_input", device), ("voice_endpoint_ms", str(endpoint_ms)),
                        ("voice_output", output), ("voice_volume", str(volume)),
                        ("voice_headphones", "on" if headphones else "off"),
                        ("voice_preview", "on" if preview else "off")))


def playback_options(output, volume):
    return {"device": output or None, "volume": volume} if output or volume != 100 else {}


class VoiceStop:
    """Treat either session stop or microphone mute as capture cancellation."""

    def __init__(self, stopped, muted):
        self.stopped, self.muted = stopped, muted

    def is_set(self):
        return self.stopped.is_set() or self.muted.is_set()

    def wait(self, seconds):
        end = monotonic() + seconds
        while not self.is_set() and (remaining := end - monotonic()) > 0:
            self.stopped.wait(min(remaining, .05))
        return self.is_set()

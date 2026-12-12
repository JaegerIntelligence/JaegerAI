"""Original, quiet interface cues for Maeve Hub."""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from functools import lru_cache
from io import BytesIO
import json
from math import exp, pi, sin
from pathlib import Path
from struct import pack
from tempfile import NamedTemporaryFile
from threading import Condition, Thread
from time import monotonic
import wave
import winsound


SETTINGS = Path(__file__).resolve().parent / "data" / "hub-sounds.json"
SAMPLE_RATE = 24_000
MOVE_INTERVAL = 0.095
PLAY_FLAGS = winsound.SND_MEMORY | winsound.SND_NODEFAULT | winsound.SND_NOSTOP

# Each note is (start time, duration, frequency in Hz, gain).
CUES = {
    "boot": ((0.00, 0.42, 261.63, 0.060), (0.06, 0.44, 392.00, 0.050),
             (0.14, 0.42, 523.25, 0.044), (0.21, 0.36, 659.25, 0.032)),
    "menu": ((0.00, 0.19, 392.00, 0.060), (0.06, 0.23, 587.33, 0.047)),
    "move": ((0.00, 0.075, 587.33, 0.035), (0.007, 0.045, 880.00, 0.013)),
    "select": ((0.00, 0.16, 440.00, 0.068), (0.036, 0.20, 659.25, 0.052)),
    "back": ((0.00, 0.14, 493.88, 0.050), (0.046, 0.17, 329.63, 0.055)),
    "error": ((0.00, 0.145, 311.13, 0.065), (0.081, 0.19, 261.63, 0.060)),
}


@lru_cache(maxsize=len(CUES))
def _cue_wave(cue):
    notes = CUES[cue]
    frames = [0.0] * (round((max(start + length for start, length, _, _ in notes) + 0.012) * SAMPLE_RATE))
    for start, length, frequency, gain in notes:
        offset = round(start * SAMPLE_RATE)
        for index in range(round(length * SAMPLE_RATE)):
            elapsed = index / SAMPLE_RATE
            attack = min(elapsed / 0.009, 1.0)
            taper = min((length - elapsed) / 0.038, 1.0)
            envelope = sin(attack * pi / 2) ** 2 * taper ** 2 * exp(-2.6 * elapsed / length)
            phase = 2 * pi * frequency * elapsed
            tone = sin(phase) + 0.16 * sin(2 * phase) + 0.07 * sin(2.99 * phase)
            frames[offset + index] += gain * envelope * tone

    with BytesIO() as buffer:
        with wave.open(buffer, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(SAMPLE_RATE)
            audio.writeframes(pack(f"<{len(frames)}h", *(round(sample * 32767) for sample in frames)))
        return buffer.getvalue()


def _stored_enabled(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))["enabled"]
    except (OSError, ValueError, KeyError, TypeError):
        return True
    return value if isinstance(value, bool) else True


def _store_enabled(path, enabled):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", prefix=".hub-sounds-", suffix=".json",
                                dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump({"enabled": enabled}, file)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class HubSounds:
    """Play short cues off the UI thread and keep the last deliberate input."""

    def __init__(self, *, settings=SETTINGS):
        self.settings = Path(settings)
        self.enabled = _stored_enabled(self.settings)
        self._ready = Condition()
        self._pending = None
        self._next_move = 0.0
        self._worker = None

    def set_enabled(self, enabled):
        """Change the preference. Return whether it was saved for the next launch."""
        with self._ready:
            self.enabled = bool(enabled)
            if not self.enabled:
                self._pending = None
        try:
            _store_enabled(self.settings, self.enabled)
        except OSError:
            return False
        return True

    def play(self, cue):
        with self._ready:
            if not self.enabled or cue not in CUES:
                return
            if cue == "move":
                now = monotonic()
                if now < self._next_move or self._pending is not None:
                    return
                self._next_move = now + MOVE_INTERVAL
            self._pending = cue
            if self._worker is None:
                self._worker = Thread(target=self._run, name="Maeve Hub sounds", daemon=True)
                self._worker.start()
            self._ready.notify()

    def _run(self):
        # winsound cannot play memory-backed WAV data asynchronously. This worker owns that wait.
        while True:
            with self._ready:
                self._ready.wait_for(lambda: self._pending is not None)
                cue, self._pending = self._pending, None
            try:
                sound = _cue_wave(cue)
                if self.enabled:
                    winsound.PlaySound(sound, PLAY_FLAGS)
            except (OSError, RuntimeError):
                continue

"""Local microphone speech recognition using Silero and faster-whisper."""

from collections import deque
from dataclasses import dataclass
from math import ceil, isfinite
from pathlib import Path
from queue import Empty, Full, Queue
import sys
from threading import Event, Lock
from time import monotonic


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime/maeve-voice"
PACKAGES = RUNTIME / "stt-packages"
MODEL = RUNTIME / "models/base.en"
SAMPLE_RATE = 16_000
FRAME_SAMPLES = 512
CONTEXT_SAMPLES = 64
FRAME_MS = 1000 * FRAME_SAMPLES / SAMPLE_RATE
MAX_SECONDS = 25
MIN_SPEECH_FRAMES = 9
MAX_PENDING_BLOCKS = 50


@dataclass(frozen=True)
class AudioInput:
    index: int
    name: str
    hostapi: str
    channels: int
    default: bool = False

    @property
    def label(self):
        return f"{self.name} ({self.hostapi})"


def _activate_packages():
    if not PACKAGES.is_dir():
        raise RuntimeError("The local voice recognition packages are unavailable.")
    location = str(PACKAGES)
    if location not in sys.path:
        sys.path.insert(0, location)


def _sounddevice():
    _activate_packages()
    try:
        import sounddevice
    except (ImportError, OSError) as error:
        raise RuntimeError("The local PortAudio microphone bridge is unavailable.") from error
    return sounddevice


def _default_input(sounddevice, host_apis):
    for provider in host_apis:
        if provider["name"] == "Windows WASAPI" and provider["default_input_device"] >= 0:
            return provider["default_input_device"]
    return sounddevice.default.device[0]


def _list_inputs(sounddevice):
    try:
        host_apis = sounddevice.query_hostapis()
        devices = sounddevice.query_devices()
        default = _default_input(sounddevice, host_apis)
    except sounddevice.PortAudioError as error:
        raise RuntimeError(f"Windows could not list microphones. {error}") from error
    rows = []
    for index, device in enumerate(devices):
        if device["max_input_channels"] < 1:
            continue
        api = host_apis[device["hostapi"]]["name"]
        rows.append(AudioInput(index, device["name"], api, device["max_input_channels"], index == default))
    return tuple(sorted(rows, key=lambda row: (not row.default, row.hostapi != "Windows WASAPI", row.name.casefold())))


def _select_input(sounddevice, selected):
    available = _list_inputs(sounddevice)
    if selected is None or selected == "":
        found = next((row for row in available if row.default), None)
    elif isinstance(selected, AudioInput):
        # Stored choices use names because PortAudio may renumber after a reconnect.
        found = next((row for row in available if row.label == selected.label), None)
    elif isinstance(selected, str):
        found = next((row for row in available if selected.casefold() in (row.name.casefold(), row.label.casefold())),
                     None)
    else:
        found = next((row for row in available if row.index == selected), None)
    if found is None:
        raise RuntimeError("The selected microphone is unavailable. Choose a connected input and try again.")
    return found


def _capture_format(sounddevice, microphone):
    try:
        settings = sounddevice.query_devices(microphone.index, kind="input")
    except sounddevice.PortAudioError as error:
        raise RuntimeError("Windows could not open the selected microphone settings.") from error
    native_rate = round(settings["default_samplerate"])
    for channels in dict.fromkeys((1, min(2, microphone.channels), microphone.channels)):
        for rate in dict.fromkeys((SAMPLE_RATE, native_rate)):
            try:
                sounddevice.check_input_settings(device=microphone.index, channels=channels, dtype="int16",
                                                 samplerate=rate)
            except sounddevice.PortAudioError:
                continue
            return rate, channels
    raise RuntimeError(f"Windows did not return a supported PCM format for {microphone.name}.")


class _AudioFrames:
    """Downmix a dedicated input and form continuous Silero frames."""

    def __init__(self, np, av, rate, channels):
        self.np = np
        self.av = av
        self.rate = rate
        self.channels = channels
        self.pending = np.empty(0, dtype=np.float32)
        self.resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE) if rate != SAMPLE_RATE else None

    def append(self, data):
        np = self.np
        samples = np.frombuffer(data, dtype=np.int16).reshape(-1, self.channels)
        if self.channels > 1:
            samples = samples.astype(np.float32).mean(axis=1).astype(np.int16)
        else:
            samples = samples[:, 0]
        if self.resampler is not None:
            frame = self.av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate = self.rate
            converted = self.resampler.resample(frame)
            if not converted:
                return ()
            samples = np.concatenate([item.to_ndarray().ravel() for item in converted])
        block = samples.astype(np.float32) * (1.0 / 32768)
        combined = np.concatenate((self.pending, block))
        complete = len(combined) // FRAME_SAMPLES * FRAME_SAMPLES
        self.pending = combined[complete:]
        return combined[:complete].reshape(-1, FRAME_SAMPLES)


class _SpeechFrames:
    """Track one utterance with finite pre-roll and a configurable silent endpoint."""

    def __init__(self, np, silero, endpoint_ms, on_speech):
        self.np = np
        self.silero = silero
        self.end_after = ceil(endpoint_ms / FRAME_MS)
        self.on_speech = on_speech
        self.hidden = np.zeros((1, 1, 128), dtype=np.float32)
        self.cell = np.zeros_like(self.hidden)
        self.context = np.zeros(CONTEXT_SAMPLES + FRAME_SAMPLES, dtype=np.float32)
        self.preroll = deque(maxlen=11)
        self.candidate = []
        self.silence = 0
        self.detected = 0
        self.confirmed = False
        self.finished = False

    def append(self, audio):
        self.context[:CONTEXT_SAMPLES] = self.context[-CONTEXT_SAMPLES:]
        self.context[CONTEXT_SAMPLES:] = audio
        score, self.hidden, self.cell = self.silero.run(None, {
            "input": self.context.reshape(1, -1), "h": self.hidden, "c": self.cell,
        })
        probability = score.item()
        if self.confirmed:
            self.candidate.append(audio)
            self.silence = 0 if probability >= .35 else self.silence + 1
            # Give brief starts and hesitations an extra quarter-second to continue.
            spoken_frames = len(self.candidate) - self.silence
            pause = self.end_after + (8 if spoken_frames < ceil(1_000 / FRAME_MS) else 0)
            self.finished = self.silence >= pause or len(self.candidate) >= ceil(MAX_SECONDS * 1000 / FRAME_MS)
            return
        self.preroll.append(audio)
        if probability >= .5:
            self.detected += 1
        else:
            self.detected = 0
        if self.detected >= MIN_SPEECH_FRAMES:
            self.confirmed = True
            self.candidate = list(self.preroll)
            if self.on_speech is not None:
                self.on_speech()

    def signal(self):
        if not self.confirmed:
            return None
        # A little tail silence helps preserve soft final consonants.
        excess = max(0, self.silence - 5)
        end = len(self.candidate) - excess
        return self.np.concatenate(self.candidate[:end])


class VoiceRecognizer:
    def __init__(self):
        self.model = None
        self.silero = None
        self.lock = Lock()

    def inputs(self):
        """List Windows microphones without opening a stream or loading Whisper."""
        return _list_inputs(_sounddevice())

    def _local_audio(self):
        _activate_packages()
        if not all((MODEL / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")):
            raise RuntimeError("The local Whisper base.en model is unavailable.")
        try:
            import av
            import numpy as np
            from faster_whisper import WhisperModel
            from faster_whisper.vad import get_vad_model
        except (ImportError, OSError) as error:
            raise RuntimeError("The local Whisper speech runtime could not load.") from error
        with self.lock:
            if self.model is None:
                self.model = WhisperModel(str(MODEL), device="cpu", compute_type="int8", local_files_only=True,
                                          cpu_threads=4, num_workers=1)
            if self.silero is None:
                # Reuse the package's CPU ONNX session with independent state per recording.
                self.silero = get_vad_model().session
        return np, av

    def _transcribe(self, audio, cancel_event):
        if audio is None or cancel_event.is_set():
            return ""
        segments, _info = self.model.transcribe(
            audio, language="en", task="transcribe", beam_size=2, condition_on_previous_text=False,
            without_timestamps=True, vad_filter=False,
        )
        pieces = []
        for segment in segments:
            if cancel_event.is_set():
                return ""
            pieces.append(segment.text.strip())
        return "" if cancel_event.is_set() else " ".join(pieces).strip()

    def listen(self, cancel_event, *, device=None, endpoint_ms=900, wait_seconds=None, on_ready=None, on_speech=None):
        """Recognize one utterance and stop capture before transcription starts."""
        if not isfinite(endpoint_ms) or not 200 <= endpoint_ms <= 3_000:
            raise ValueError("Speech endpoint must be between 200 and 3,000 milliseconds.")
        if wait_seconds is not None and (not isfinite(wait_seconds) or wait_seconds <= 0):
            raise ValueError("Speech wait must be positive, or None to wait until stopped.")
        if cancel_event.is_set():
            return ""
        sounddevice = _sounddevice()
        microphone = _select_input(sounddevice, device)
        rate, channels = _capture_format(sounddevice, microphone)
        np, av = self._local_audio()
        incoming = Queue(maxsize=MAX_PENDING_BLOCKS)
        stalled = Event()

        def collect(data, _frames, _timing, status):
            if status.input_overflow:
                stalled.set()
            try:
                incoming.put_nowait(bytes(data))
            except Full:
                stalled.set()

        if cancel_event.is_set():
            return ""
        audio = _AudioFrames(np, av, rate, channels)
        speech = _SpeechFrames(np, self.silero, endpoint_ms, on_speech)
        try:
            with sounddevice.RawInputStream(device=microphone.index, samplerate=rate, channels=channels, dtype="int16",
                                            blocksize=round(rate * FRAME_MS / 1_000), callback=collect):
                if on_ready is not None:
                    on_ready()
                deadline = monotonic() + wait_seconds if wait_seconds is not None else None
                last_block = monotonic()
                while not cancel_event.is_set() and not speech.finished:
                    if not speech.confirmed and deadline is not None and monotonic() >= deadline:
                        break
                    if stalled.is_set():
                        raise RuntimeError("Microphone audio could not keep up. Try again.")
                    try:
                        data = incoming.get(timeout=.08)
                    except Empty:
                        if monotonic() - last_block > 3:
                            raise RuntimeError("The microphone stopped responding. Check the selected input.")
                        continue
                    last_block = monotonic()
                    for block in audio.append(data):
                        speech.append(block)
                        if speech.finished:
                            break
        except sounddevice.PortAudioError as error:
            raise RuntimeError(f"Windows could not use {microphone.name}. {error}") from error
        return self._transcribe(speech.signal(), cancel_event)

    def transcribe_wav(self, path, cancel_event=None):
        """Run the offline recognizer against a supplied PCM WAV file."""
        import wave

        cancel_event = cancel_event if cancel_event is not None else Event()
        if cancel_event.is_set():
            return ""
        np, av = self._local_audio()
        with wave.open(str(path), "rb") as source:
            if source.getsampwidth() != 2 or source.getnchannels() < 1:
                raise ValueError("Choose a 16-bit PCM WAV file.")
            rate = source.getframerate()
            audio = _AudioFrames(np, av, rate, source.getnchannels())
            speech = _SpeechFrames(np, self.silero, 900, None)
            while not (cancel_event.is_set() or speech.finished):
                data = source.readframes(round(rate * FRAME_MS / 1_000))
                if not data:
                    break
                for block in audio.append(data):
                    speech.append(block)
                    if speech.finished:
                        break
            return self._transcribe(speech.signal(), cancel_event)

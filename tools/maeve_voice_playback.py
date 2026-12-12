"""Cancellable local speech synthesis and WAV playback for the desktop app."""

from array import array
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import monotonic
import wave
import winsound

from tools import pocket_speech
from tools import maeve_voice_gpu
from tools.maeve_voice_profiles import GPU_PRESET, pocket_preset
from tools.maeve_voice_session import DELIVERY


_MAX_RENDER_SECONDS = 180
_CHECK_INTERVAL = 0.05
_PLAYBACK = Lock()
_WASAPI = "Windows WASAPI"

# Use an explicit installed voice token and file stream so synthesis also works
# in Windows sessions without the legacy default SAPI speaker token.
_WINDOWS_RENDER = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
$request = [Console]::In.ReadToEnd() | ConvertFrom-Json
$speaker = New-Object -ComObject SAPI.SpVoice
$stream = New-Object -ComObject SAPI.SpFileStream
$token = New-Object -ComObject SAPI.SpObjectToken
$token.SetId('HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\TTS_MS_EN-US_ZIRA_11.0', $null, $false)
$stream.Open([string] $request.output, 3, $false) # SSFMCreateForWrite
try {
    $speaker.AudioOutputStream = $stream
    $speaker.Voice = $token
    $speaker.Rate = -1
    [void] $speaker.Speak([string] $request.text, 16) # SVSFIsNotXML
} finally {
    $stream.Close()
}
"""


class _BasicJobLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD), ("minimum_working_set", ctypes.c_size_t),
        ("maximum_working_set", ctypes.c_size_t), ("active_processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class _ExtendedJobLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicJobLimits), ("io_counters", ctypes.c_uint64 * 6),
        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
    ]


@contextmanager
def _synthesis_job(pid):
    """Bind the waiting renderer and its children to a kill-on-close Windows job."""
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    handle, flag, number, pointer = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p
    create = kernel.CreateJobObjectW
    create.argtypes, create.restype = (pointer, wintypes.LPCWSTR), handle
    configure = kernel.SetInformationJobObject
    configure.argtypes, configure.restype = (handle, ctypes.c_int, pointer, number), flag
    open_process = kernel.OpenProcess
    open_process.argtypes, open_process.restype = (number, flag, number), handle
    assign = kernel.AssignProcessToJobObject
    assign.argtypes, assign.restype = (handle, handle), flag
    close = kernel.CloseHandle
    close.argtypes, close.restype = (handle,), flag

    job = create(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = _ExtendedJobLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not configure(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        process = open_process(0x0101, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not process:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not assign(job, process):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            close(process)
        yield
    finally:
        close(job)


def _render(text, preset, output, cancel_event, *, delivery="neutral"):
    if cancel_event.is_set():
        return False
    executable = Path(sys.executable)
    if executable.name.casefold() == "pythonw.exe":
        executable = executable.with_name("python.exe")
    command = [str(executable), "-B", "-E", "-S", "-X", "utf8", "-m", "tools.maeve_voice_playback"]
    payload = json.dumps({"text": text, "preset": preset, "output": str(output), "delivery": delivery})
    with subprocess.Popen(
        command, cwd=pocket_speech.ROOT, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        try:
            # The worker reads its request before starting Pocket, FFmpeg, or PowerShell.
            with _synthesis_job(process.pid):
                deadline = monotonic() + _MAX_RENDER_SECONDS
                while not cancel_event.is_set():
                    if monotonic() >= deadline:
                        raise RuntimeError("Local speech synthesis timed out.")
                    try:
                        process.communicate(payload, timeout=_CHECK_INTERVAL)
                    except subprocess.TimeoutExpired:
                        payload = None
                    else:
                        if cancel_event.is_set():
                            return False
                        if process.returncode:
                            engine = "Windows" if preset == "zira" else "Pocket TTS"
                            raise RuntimeError(f"{engine} could not synthesize the reply.")
                        return True
                return False
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()


def _duration(path):
    try:
        with wave.open(str(path), "rb") as audio:
            seconds = audio.getnframes() / audio.getframerate()
    except (EOFError, wave.Error, ZeroDivisionError) as error:
        raise RuntimeError("The local speech file is not a valid WAV.") from error
    if seconds <= 0:
        raise RuntimeError("The local speech file is empty.")
    return seconds


@dataclass(frozen=True)
class AudioOutput:
    id: str
    label: str
    index: int
    hostapi: str


def _output_audio():
    from tools.maeve_stt import _activate_packages

    try:
        _activate_packages()
        import sounddevice
    except (ImportError, OSError, RuntimeError) as error:
        raise RuntimeError("The local audio output bridge is unavailable.") from error
    return sounddevice


def _list_outputs(sounddevice):
    try:
        providers = sounddevice.query_hostapis()
        devices = sounddevice.query_devices()
    except sounddevice.PortAudioError as error:
        raise RuntimeError("Windows could not list the audio outputs.") from error
    wasapi = []
    legacy = []
    for index, entry in enumerate(devices):
        if entry["max_output_channels"] <= 0:
            continue
        hostapi = providers[entry["hostapi"]]["name"]
        label = entry["name"]
        identifier = f"{hostapi}|{label}"
        option = AudioOutput(identifier, label, index, hostapi)
        (wasapi if hostapi == _WASAPI else legacy).append(option)
    available = wasapi or legacy
    return tuple(sorted(available, key=lambda output: output.label.casefold())), providers


def outputs() -> tuple[AudioOutput, ...]:
    """List available playback endpoints without opening an audio stream."""
    available, _providers = _list_outputs(_output_audio())
    return available


def _selected_output(sounddevice, device):
    available, providers = _list_outputs(sounddevice)
    if device:
        option = next((output for output in available if output.id == device), None)
        if option is None:
            raise RuntimeError("The selected audio output is unavailable. Choose another speaker or Windows default.")
        return option.index, option.hostapi
    for provider in providers:
        if provider["name"] == _WASAPI and provider["default_output_device"] >= 0:
            return provider["default_output_device"], _WASAPI
    return None, None


def _play_output(path, cancel_event, *, on_play, device, volume):
    sounddevice = _output_audio()
    index, hostapi = _selected_output(sounddevice, device)
    options = sounddevice.WasapiSettings(auto_convert=True) if hostapi == _WASAPI else None
    with wave.open(str(path), "rb") as audio:
        if audio.getsampwidth() != 2 or audio.getcomptype() != "NONE":
            raise RuntimeError("Selected output and volume require a 16-bit PCM WAV file.")
        channels, rate = audio.getnchannels(), audio.getframerate()
        samples = audio.readframes(audio.getnframes())
    if volume == 0:
        samples = bytes(len(samples))
    elif volume != 100:
        gain = volume / 100
        adjusted = array("h", (round(value * gain) for value in array("h", samples)))
        samples = adjusted.tobytes()
    if cancel_event.is_set():
        return False

    finished = Event()
    first_buffer = Event()
    offset = 0

    def feed(output, _frames, _time_info, _status):
        nonlocal offset
        if cancel_event.is_set():
            raise sounddevice.CallbackAbort
        count = min(len(output), len(samples) - offset)
        output[:count] = samples[offset:offset + count]
        if count < len(output):
            output[count:] = bytes(len(output) - count)
        offset += count
        first_buffer.set()
        if offset == len(samples):
            raise sounddevice.CallbackStop

    try:
        with sounddevice.RawOutputStream(device=index, channels=channels, dtype="int16", samplerate=rate,
                                         extra_settings=options, callback=feed, finished_callback=finished.set):
            deadline = monotonic() + len(samples) / (rate * channels * 2) + 5
            while not cancel_event.is_set():
                complete = finished.wait(_CHECK_INTERVAL)
                if first_buffer.is_set() and on_play is not None:
                    on_play()
                    on_play = None
                if complete:
                    if offset < len(samples) and not cancel_event.is_set():
                        raise RuntimeError("Windows stopped playing the voice audio unexpectedly.")
                    return not cancel_event.is_set()
                if monotonic() >= deadline:
                    raise RuntimeError("Windows did not finish playing the voice audio.")
            return False
    except sounddevice.PortAudioError as error:
        raise RuntimeError("Windows could not play the selected audio output.") from error


def play_wave(path, cancel_event, *, on_play=None, device=None, volume=100) -> bool:
    """Play a WAV, returning False if the caller cancels before or during playback."""
    while not cancel_event.is_set():
        if _PLAYBACK.acquire(timeout=_CHECK_INTERVAL):
            break
    else:
        return False
    try:
        if cancel_event.is_set():
            return False
        path = Path(path).resolve(strict=True)
        seconds = _duration(path)
        volume = max(0, min(100, int(volume)))
        if cancel_event.is_set():
            return False
        if device or volume != 100:
            return _play_output(path, cancel_event, on_play=on_play, device=device, volume=volume)
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        try:
            if on_play is not None:
                on_play()
            return not cancel_event.wait(seconds)
        finally:
            winsound.PlaySound(None, 0)
    finally:
        _PLAYBACK.release()


class PcmPlayer:
    """Plays 16-bit mono audio chunks the moment they arrive (her streaming GPU voice), through one output stream.

    write() blocks only while the device buffer is full, so a reply plays while the rest is still being made.
    A Stop, Interrupt or talk-over (cancel_event) silences it within a few hundredths of a second.
    """

    _SLICE_SECONDS = 0.05

    def __init__(self, cancel_event, *, on_play=None, device=None, volume=100):
        self._cancel = cancel_event
        self._on_play = on_play
        self._device = device
        self._volume = max(0, min(100, int(volume)))
        self._stream = None
        self._rate = None
        self._locked = False
        self.played = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close(drain=not self._cancel.is_set())

    def _open(self, rate):
        if self._stream is not None and self._rate == rate:
            return
        self.close(drain=True)
        while not self._locked:
            if self._cancel.is_set():
                return
            self._locked = _PLAYBACK.acquire(timeout=_CHECK_INTERVAL)
        sounddevice = _output_audio()
        index, hostapi = _selected_output(sounddevice, self._device)
        options = sounddevice.WasapiSettings(auto_convert=True) if hostapi == _WASAPI else None
        try:
            self._stream = sounddevice.RawOutputStream(device=index, channels=1, dtype="int16", samplerate=rate,
                                                       extra_settings=options)
            self._stream.start()
        except sounddevice.PortAudioError as error:
            self._stream = None
            raise RuntimeError("Windows could not play the selected audio output.") from error
        self._rate = rate

    def write(self, pcm, rate) -> bool:
        """Queue audio for the speaker. False once cancelled."""
        if self._cancel.is_set():
            self.close(drain=False)
            return False
        if not pcm:
            return True
        self._open(rate)
        if self._stream is None:
            return False
        if self._volume != 100:
            gain = self._volume / 100
            pcm = array("h", (round(value * gain) for value in array("h", pcm))).tobytes()
        step = max(2, int(rate * self._SLICE_SECONDS) * 2)
        for start in range(0, len(pcm), step):
            if self._cancel.is_set():
                self.close(drain=False)
                return False
            try:
                self._stream.write(pcm[start:start + step])
            except Exception as error:  # PortAudioError, or the device vanished
                self.close(drain=False)
                raise RuntimeError("Windows stopped playing the voice audio unexpectedly.") from error
            if not self.played:
                self.played = True
                if self._on_play is not None:
                    self._on_play()
        return True

    def silence(self, seconds) -> bool:
        """A short pause between sentences (only once something has played at this rate)."""
        if self._stream is None or self._rate is None:
            return not self._cancel.is_set()
        return self.write(bytes(int(self._rate * seconds) * 2), self._rate)

    def close(self, drain=True):
        stream, self._stream = self._stream, None
        self._rate = None
        if stream is not None:
            try:
                if drain and not self._cancel.is_set():
                    stream.stop()   # waits for what is buffered to play out
                else:
                    stream.abort()  # silence now
                stream.close()
            except Exception:
                pass
        if self._locked:
            self._locked = False
            _PLAYBACK.release()


def stream_gpu(text, cancel_event, on_chunk, *, delivery="neutral"):
    """Her GPU voice, chunk by chunk. True/False (cancelled), or None: no GPU voice could start, use the fallback."""
    if cancel_event.is_set():
        return False
    rate = DELIVERY.get(delivery, DELIVERY["neutral"])[0]
    delivered = []

    def deliver(pcm, sample_rate):
        delivered.append(True)
        on_chunk(pcm, sample_rate)

    try:
        return maeve_voice_gpu.stream(text, deliver, cancel_event, rate=rate)
    except (OSError, RuntimeError) as error:
        if cancel_event.is_set():
            return False
        if delivered:
            raise
        print(f"Maeve's GPU voice failed; using Pocket for this reply. {error}", file=sys.stderr)
        return None


def wave_chunk(path):
    """A rendered WAV as (16-bit mono PCM, sample rate) for PcmPlayer; None if it has another format."""
    with wave.open(str(path), "rb") as audio:
        if audio.getsampwidth() != 2 or audio.getnchannels() != 1 or audio.getcomptype() != "NONE":
            return None
        return audio.readframes(audio.getnframes()), audio.getframerate()


def warm(preset) -> None:
    """Start loading her GPU voice in the background when it is the chosen voice (no-op otherwise)."""
    if preset == GPU_PRESET:
        maeve_voice_gpu.warm()


def _render_gpu(text, output, cancel_event, delivery):
    """Her own voice on the GPU. None means: use the Pocket fallback for this slice."""
    rate = DELIVERY.get(delivery, DELIVERY["neutral"])[0]
    try:
        rendered = maeve_voice_gpu.render(text, output, cancel_event, rate=rate)
        if rendered:
            _duration(output)
        return rendered
    except (OSError, RuntimeError) as error:
        if cancel_event.is_set():
            return False
        print(f"Maeve's GPU voice failed; using Pocket for this reply. {error}", file=sys.stderr)
        output.unlink(missing_ok=True)
        return None


def render_wave(text, preset, output, cancel_event, *, delivery="neutral") -> bool:
    """Render one utterance through her chosen engine, falling back to Pocket and then Windows."""
    if cancel_event.is_set():
        return False
    if preset == GPU_PRESET:
        rendered = _render_gpu(text, output, cancel_event, delivery)
        if rendered is not None:
            return rendered
    preset = pocket_preset(preset)
    try:
        rendered = _render(text, preset, output, cancel_event, delivery=delivery)
        if rendered:
            _duration(output)
        return rendered
    except (OSError, RuntimeError):
        if cancel_event.is_set():
            return False
        if preset == "zira":
            raise
        output.unlink(missing_ok=True)
        rendered = _render(text, "zira", output, cancel_event)
        if rendered:
            _duration(output)
        return rendered


def speak(text, preset, cancel_event, *, on_play=None, device=None, volume=100, delivery="neutral") -> bool:
    """Synthesize and play local speech, using Windows as the synthesis fallback.

    Her GPU voice streams: playback starts with the first chunk while the rest is still being made.
    """
    if cancel_event.is_set():
        return False
    if preset == GPU_PRESET:
        with PcmPlayer(cancel_event, on_play=on_play, device=device, volume=volume) as player:
            streamed = stream_gpu(text, cancel_event, player.write, delivery=delivery)
        if streamed is not None:
            return bool(streamed) and player.played and not cancel_event.is_set()
    with TemporaryDirectory(dir=pocket_speech.ROOT / "data") as directory:
        output = Path(directory) / "reply.wav"
        rendered = render_wave(text, preset, output, cancel_event, delivery=delivery)
        return rendered and play_wave(output, cancel_event, on_play=on_play, device=device, volume=volume)


def _run_worker():
    request = json.load(sys.stdin)
    output = Path(request["output"])
    if request["preset"] == "zira":
        powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_RENDER],
            input=json.dumps(request), encoding="utf-8", check=True, timeout=_MAX_RENDER_SECONDS,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        rate, temperature = DELIVERY.get(request.get("delivery"), DELIVERY["neutral"])
        pocket_speech.render(request["text"], request["preset"], output, rate=rate, temperature=temperature)


if __name__ == "__main__":
    try:
        _run_worker()
    except (OSError, RuntimeError, subprocess.SubprocessError):
        raise SystemExit(1)

"""Client for Maeve's own GPU voice.

Engines, in order (2026-12-12, the user's pick): Qwen3-TTS 0.6B Base cloning his clip (tools/maeve_voice_qwen_worker.py,
streams audio as it is made), then Chatterbox Turbo (tools/maeve_voice_gpu_worker.py). Only one is loaded at a time:
Chatterbox starts only when the Qwen voice can't. When neither can, tools.maeve_voice_playback falls back to Pocket
"warm" and then Windows.

One worker per engine per Maeve process. It starts on first use or on warm(), keeps the voice loaded between sentences, and
unloads itself after IDLE_SECONDS without speech, so pictures and video get the ~3 GB of VRAM back. unload() also
works from another Maeve process (Hub, Studio): it ends the worker named in the PID file.

render() raises RuntimeError on any engine problem; tools.maeve_voice_playback.render_wave then falls back to Pocket.
After a failed start it stays off for RETRY_SECONDS, so a missing GPU doesn't stall every sentence.
"""

import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Event, Lock, Thread
import time

ROOT = Path(__file__).resolve().parents[1]
VOICE = ROOT / "runtime" / "maeve-voice"
PROFILE = VOICE / "maeve-voice"
WORKER = ROOT / "tools" / "maeve_voice_gpu_worker.py"          # Chatterbox Turbo (fallback)
QWEN_WORKER = ROOT / "tools" / "maeve_voice_qwen_worker.py"     # Qwen3-TTS 0.6B Base (her live voice)
LOG = ROOT / "data" / "maeve-voice-gpu.log"
PID_FILE = ROOT / "data" / "maeve-voice-gpu.pid"
QWEN_PID_FILE = ROOT / "data" / "maeve-voice-qwen.pid"
IDLE_SECONDS = 300
START_SECONDS = 180
SENTENCE_SECONDS = 90
RETRY_SECONDS = 600
MIN_VRAM_GB = 12  # her chat model and this voice share the card; smaller cards (the 8 GB laptop) use Pocket
_POLL = 0.05
_REAP_EVERY = 5


def bundled_python():
    """Maeve's bundled Python (ai-toolkit/.uv/python/cpython-3.12.*); the worker adds the engine packages itself."""
    found = sorted((ROOT / "ai-toolkit" / ".uv" / "python").glob("cpython-3.12.*-windows-x86_64-none/python.exe"),
                   reverse=True)
    if found:
        return found[0]
    executable = Path(sys.executable)
    return executable.with_name("python.exe") if executable.name.casefold() == "pythonw.exe" else executable


def turbo_installed():
    """True when Chatterbox Turbo, its model and Maeve's voice reference are all on this computer."""
    return all(path.exists() for path in (
        VOICE / "chatterbox-env" / "Lib" / "site-packages" / "chatterbox",
        VOICE / "chatterbox-turbo" / "t3_turbo_v1.safetensors",
        PROFILE / "voice.json", PROFILE / "reference.wav", WORKER,
    ))


def qwen_installed():
    """True when the Qwen3 voice (faster-qwen3-tts env + 0.6B Base model) and her clip with its words are here."""
    return all(path.exists() for path in (
        VOICE / "qwen-live-env" / "Lib" / "site-packages" / "faster_qwen3_tts",
        VOICE / "qwen-small" / "model.safetensors", VOICE / "qwen-small" / "speech_tokenizer" / "model.safetensors",
        PROFILE / "voice.json", PROFILE / "original-pick.wav", PROFILE / "reference.txt", QWEN_WORKER,
    ))


def installed():
    """True when any of her GPU voice engines is on this computer."""
    return qwen_installed() or turbo_installed()


_GPU = {}


def gpu_memory_gb():
    """Total memory of the first NVIDIA GPU in GB (0 when there is none), checked once per process."""
    if "total" not in _GPU:
        try:
            found = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                                   capture_output=True, text=True, timeout=10,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _GPU["total"] = int(found.stdout.split()[0]) / 1024 if found.returncode == 0 else 0.0
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            _GPU["total"] = 0.0
    return _GPU["total"]


def minimum_vram_gb():
    try:
        value = json.loads((PROFILE / "voice.json").read_text(encoding="utf-8")).get("min_vram_gb", MIN_VRAM_GB)
        return float(value)
    except (OSError, ValueError, TypeError):
        return MIN_VRAM_GB


class _Worker:
    """One engine's worker process. streams=True: it can send audio chunks as they are made (the Qwen worker)."""

    def __init__(self, name="chatterbox-turbo", script=None, pid_file=None, is_installed=None, streams=False):
        self.name = name
        self._script = script
        self._pid_file = pid_file
        self._is_installed = is_installed
        self.streams = streams
        self._lock = Lock()          # one request at a time; guards process state
        self._process = None
        self._replies = None
        self._job = None
        self._log = None
        self._next_id = 0
        self._last_used = 0.0
        self._failed_until = 0.0
        self.last_error = ""
        self.load_seconds = None
        self.last_first_audio_s = None
        self._reaper = None
        self._starting = Event()

    # ----- life cycle -----
    def running(self):
        return self._process is not None and self._process.poll() is None

    def _spawn(self):
        LOG.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(LOG, "a", encoding="utf-8", errors="replace")
        self._log.write(f"\n--- voice worker start {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        self._log.flush()
        self._process = subprocess.Popen(
            [str(bundled_python()), "-B", "-E", "-s", "-X", "utf8", str(self._script or WORKER)],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log,
            encoding="utf-8", errors="replace", bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._job = _kill_with_parent(self._process.pid)
        self._replies = Queue()
        process, replies = self._process, self._replies

        def read():
            try:
                for line in process.stdout:
                    try:
                        replies.put(json.loads(line))
                    except ValueError:
                        continue
            except (OSError, ValueError):  # the pipe was closed by unload()
                pass
            replies.put(None)

        Thread(target=read, name="Maeve voice replies", daemon=True).start()

    def _await(self, predicate, timeout, cancel):
        deadline = time.monotonic() + timeout
        while True:
            if cancel is not None and cancel.is_set():
                return "cancelled"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("Maeve's GPU voice did not answer in time.")
            try:
                message = self._replies.get(timeout=min(_POLL, remaining))
            except Empty:
                continue
            if message is None:
                raise RuntimeError("Maeve's GPU voice stopped unexpectedly. See data\\maeve-voice-gpu.log.")
            if predicate(message):
                return message

    def _ensure(self, cancel=None):
        """Start the worker if needed. Returns False if the caller cancelled while it loaded (it keeps loading)."""
        if self.running() and not self._starting.is_set():
            return True
        if time.monotonic() < self._failed_until:
            raise RuntimeError(f"Maeve's GPU voice is off for now. {self.last_error}")
        if not self.installed():
            self._fail("Maeve's GPU voice is not installed on this computer.")
        if not self.running() and gpu_memory_gb() < minimum_vram_gb():
            self._fail(f"Maeve's GPU voice needs a graphics card with at least {minimum_vram_gb():g} GB "
                       f"(this one has {gpu_memory_gb():.0f} GB), so she uses her Pocket voice here.")
        if not self.running():
            self._spawn()
            self._starting.set()
        try:
            ready = self._await(lambda message: "ready" in message, START_SECONDS, cancel)
        except RuntimeError as error:
            self._stop_locked()
            self._fail(str(error))
        if ready == "cancelled":
            return False
        self._starting.clear()
        if not ready.get("ready"):
            self._stop_locked()
            self._fail(f"Maeve's GPU voice could not start. {ready.get('error', '')}".strip())
        self.load_seconds = ready.get("load_s")
        self.last_error = ""
        _write_pid(ready.get("pid") or self._process.pid, self.pid_file())
        self._last_used = time.monotonic()
        self._start_reaper()
        return True

    def _fail(self, message):
        self.last_error = message
        self._failed_until = time.monotonic() + RETRY_SECONDS
        raise RuntimeError(message)

    def _start_reaper(self):
        if self._reaper is not None and self._reaper.is_alive():
            return

        def reap():
            while True:
                time.sleep(_REAP_EVERY)
                with self._lock:
                    if not self.running():
                        self._stop_locked()
                        return
                    if time.monotonic() - self._last_used >= IDLE_SECONDS:
                        self._stop_locked()
                        return

        self._reaper = Thread(target=reap, name="Maeve voice idle unload", daemon=True)
        self._reaper.start()

    def _stop_locked(self):
        process, self._process = self._process, None
        self._starting.clear()
        if process is not None:
            try:
                if process.poll() is None:
                    process.stdin.write(json.dumps({"quit": True}) + "\n")
                    process.stdin.flush()
                    process.wait(5)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
            if process.poll() is None:
                process.kill()
                process.wait()
            for pipe in (process.stdin, process.stdout):
                try:
                    pipe.close()
                except (OSError, ValueError):
                    pass
        if self._job is not None:
            _close_handle(self._job)
            self._job = None
        if self._log is not None:
            self._log.close()
            self._log = None
        _clear_pid(self.pid_file())

    def pid_file(self):
        return self._pid_file or PID_FILE

    def installed(self):
        return (self._is_installed or installed)()

    def usable(self):
        """Installed, a big enough card, and not switched off by a recent failure."""
        return self.installed() and time.monotonic() >= self._failed_until and gpu_memory_gb() >= minimum_vram_gb()

    # ----- public -----
    def warm(self):
        """Load the voice in the background (no-op if it is loaded, loading, or recently failed)."""
        if self.running() or not self.usable():
            return

        def load():
            with self._lock:
                try:
                    self._ensure()
                except RuntimeError:
                    pass

        Thread(target=load, name="Maeve voice warm-up", daemon=True).start()

    def render(self, text, output, cancel_event, *, rate=1.0):
        """Render one slice to a 16-bit WAV. False if cancelled; RuntimeError if the engine failed."""
        while not self._lock.acquire(timeout=_POLL):
            if cancel_event.is_set():
                return False
        try:
            if not self._ensure(cancel_event):
                return False
            self._next_id += 1
            ident = self._next_id
            try:
                self._process.stdin.write(json.dumps({"id": ident, "text": text, "output": str(output),
                                                      "rate": rate}) + "\n")
                self._process.stdin.flush()
            except (OSError, ValueError) as error:
                self._stop_locked()
                raise RuntimeError("Maeve's GPU voice stopped unexpectedly.") from error
            try:
                reply = self._await(lambda message: message.get("id") == ident, SENTENCE_SECONDS, cancel_event)
                if reply == "cancelled":
                    # Let the in-flight sentence finish so the next request starts clean.
                    reply = self._await(lambda message: message.get("id") == ident, SENTENCE_SECONDS, None)
                    Path(output).unlink(missing_ok=True)
                    return False
            except RuntimeError:
                self._stop_locked()
                raise
            finally:
                self._last_used = time.monotonic()
            if not reply.get("ok"):
                raise RuntimeError(f"Maeve's GPU voice could not say that. {reply.get('error', '')}".strip())
            return True
        finally:
            self._lock.release()

    def stream(self, text, on_chunk, cancel_event, *, rate=1.0):
        """Speak one slice as 16-bit mono chunks: on_chunk(pcm_bytes, sample_rate) is called as audio is made.

        True when done, False if cancelled (the worker stops between chunks), RuntimeError if the engine failed.
        """
        if not self.streams:
            raise RuntimeError(f"{self.name} does not stream.")
        while not self._lock.acquire(timeout=_POLL):
            if cancel_event.is_set():
                return False
        try:
            if not self._ensure(cancel_event):
                return False
            self._next_id += 1
            ident = self._next_id
            try:
                self._process.stdin.write(json.dumps({"id": ident, "text": text, "stream": True,
                                                      "rate": rate}) + "\n")
                self._process.stdin.flush()
            except (OSError, ValueError) as error:
                self._stop_locked()
                raise RuntimeError("Maeve's GPU voice stopped unexpectedly.") from error
            asked_to_stop = False
            try:
                while True:
                    if cancel_event.is_set() and not asked_to_stop:
                        asked_to_stop = True
                        try:
                            self._process.stdin.write(json.dumps({"cancel": ident}) + "\n")
                            self._process.stdin.flush()
                        except (OSError, ValueError):
                            pass
                    message = self._await(lambda message: message.get("id") == ident, SENTENCE_SECONDS, None)
                    if "pcm" in message:
                        if not asked_to_stop:
                            on_chunk(base64.b64decode(message["pcm"]), int(message.get("sr", 24000)))
                        self._last_used = time.monotonic()
                        continue
                    break
            except RuntimeError:
                self._stop_locked()
                raise
            finally:
                self._last_used = time.monotonic()
            if asked_to_stop or message.get("cancelled"):
                return False
            if not message.get("ok"):
                raise RuntimeError(f"Maeve's GPU voice could not say that. {message.get('error', '')}".strip())
            self.last_first_audio_s = message.get("first_s")
            return True
        finally:
            self._lock.release()

    def unload(self):
        with self._lock:
            self._stop_locked()


_QWEN = _Worker("qwen-small", QWEN_WORKER, QWEN_PID_FILE, lambda: qwen_installed(), streams=True)
_TURBO = _Worker("chatterbox-turbo", None, None, lambda: turbo_installed())
_WORKER = _TURBO  # kept for older callers and tests


def engines():
    """Her GPU voices in the order to try them (Qwen small, then Chatterbox Turbo)."""
    return (_QWEN, _TURBO)


def _usable():
    return [worker for worker in engines() if worker.usable()]


def warm():
    """Load her first usable GPU voice in the background while she thinks."""
    for worker in engines():
        if worker.running():
            return
    for worker in _usable()[:1]:
        worker.warm()


def _step_aside(chosen):
    """Free the card from any other engine before this one starts (only one GPU voice is loaded at a time)."""
    for worker in engines():
        if worker is not chosen and worker.running():
            worker.unload()


def _next_engine(worker, error):
    """After an engine failed, keep it off for a while so the next one gets the card."""
    if not worker.last_error:
        worker.last_error = str(error)
    worker._failed_until = max(worker._failed_until, time.monotonic() + RETRY_SECONDS)
    worker.unload()


def render(text, output, cancel_event, *, rate=1.0):
    """Render one slice to a 16-bit WAV with the first engine that works. False if cancelled."""
    failure = None
    for worker in _usable():
        _step_aside(worker)
        try:
            return worker.render(text, output, cancel_event, rate=rate)
        except RuntimeError as error:
            if cancel_event.is_set():
                return False
            failure = error
            _next_engine(worker, error)
    raise RuntimeError(str(failure) if failure else "Maeve's GPU voice can't run on this computer.")


def stream(text, on_chunk, cancel_event, *, rate=1.0):
    """Speak one slice, calling on_chunk(pcm_bytes, sample_rate) as audio is ready. False if cancelled.

    Qwen streams in chunks of about 0.7 s; Chatterbox (its fallback) renders the whole slice and hands it over at
    once. An engine that fails before any audio was handed over falls back to the next one; after that the error is
    raised, so a sentence is never heard twice.
    """
    failure = None
    for worker in _usable():
        _step_aside(worker)
        delivered = []

        def deliver(pcm, sample_rate):
            delivered.append(True)
            on_chunk(pcm, sample_rate)

        try:
            if worker.streams:
                return worker.stream(text, deliver, cancel_event, rate=rate)
            return _render_as_chunk(worker, text, deliver, cancel_event, rate)
        except RuntimeError as error:
            if cancel_event.is_set():
                return False
            if delivered:
                raise
            failure = error
            _next_engine(worker, error)
    raise RuntimeError(str(failure) if failure else "Maeve's GPU voice can't run on this computer.")


def _render_as_chunk(worker, text, on_chunk, cancel_event, rate):
    import tempfile
    import wave

    LOG.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="voice-", dir=LOG.parent) as folder:
        output = Path(folder) / "slice.wav"
        if not worker.render(text, output, cancel_event, rate=rate):
            return False
        with wave.open(str(output), "rb") as audio:
            if audio.getsampwidth() != 2 or audio.getnchannels() != 1:
                raise RuntimeError("Maeve's GPU voice made audio in an unexpected format.")
            on_chunk(audio.readframes(audio.getnframes()), audio.getframerate())
        return True


def active_engine():
    """The engine that would speak next ("qwen-small", "chatterbox-turbo") or "" when none can."""
    for worker in engines():
        if worker.running():
            return worker.name
    usable = _usable()
    return usable[0].name if usable else ""


def status():
    return {"installed": installed(), "engine": active_engine(),
            "engines": {worker.name: {"installed": worker.installed(), "running": worker.running(),
                                      "load_s": worker.load_seconds, "last_error": worker.last_error}
                        for worker in engines()}}


def unload():
    """Free the voice's VRAM now: this process's workers, or another Maeve process's (via the PID files)."""
    for worker in engines():
        if worker.running():
            worker.unload()
    for pid_file in (QWEN_PID_FILE, PID_FILE):
        pid = _read_pid(pid_file)
        if pid and _is_worker(pid):
            _terminate(pid)
        _clear_pid(pid_file)


# ----- small Windows helpers -----

def _write_pid(pid, pid_file=None):
    try:
        (pid_file or PID_FILE).write_text(str(int(pid)), encoding="utf-8")
    except OSError:
        pass


def _read_pid(pid_file=None):
    try:
        return int((pid_file or PID_FILE).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _clear_pid(pid_file=None):
    try:
        (pid_file or PID_FILE).unlink(missing_ok=True)
    except OSError:
        pass


def _kernel():
    return ctypes.WinDLL("kernel32.dll", use_last_error=True)


def _close_handle(handle):
    try:
        _kernel().CloseHandle(wintypes.HANDLE(handle))
    except OSError:
        pass


def _kill_with_parent(pid):
    """Put the worker in a kill-on-close job held by this process, so it never outlives Maeve."""
    if os.name != "nt":
        return None
    kernel = _kernel()
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.OpenProcess.restype = wintypes.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return None
    from tools.maeve_voice_playback import _ExtendedJobLimits  # lazy: playback imports this module

    limits = _ExtendedJobLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    kernel.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(limits), ctypes.sizeof(limits))
    process = kernel.OpenProcess(0x0101, False, pid)
    if process:
        kernel.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(process))
        kernel.CloseHandle(wintypes.HANDLE(process))
    return job


def _is_worker(pid):
    """Only end a process that is a Python started from this MaeveAI folder."""
    if os.name != "nt":
        return False
    kernel = _kernel()
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, buffer, ctypes.byref(size)):
            return False
        image = Path(buffer.value)
        return image.name.casefold() == "python.exe" and str(image).casefold().startswith(str(ROOT).casefold())
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def _terminate(pid):
    kernel = _kernel()
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x0001 | 0x00100000, False, pid)  # PROCESS_TERMINATE | SYNCHRONIZE
    if handle:
        try:
            kernel.TerminateProcess(wintypes.HANDLE(handle), 1)
            kernel.WaitForSingleObject(wintypes.HANDLE(handle), 5000)
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))

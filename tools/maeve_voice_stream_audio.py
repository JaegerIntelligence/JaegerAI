"""Prepare spoken slices in order while the previous slice plays.

Her GPU voice streams: each sentence's audio arrives in chunks of about 0.7 s and plays as it arrives, through one
output stream (maeve_voice_playback.PcmPlayer), while the next sentence is already being made. Pocket and Windows
slices are rendered to WAV files and played whole, as before.
"""

from pathlib import Path
from queue import Empty, Full, Queue
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread

from tools import maeve_voice_playback as audio
from tools.maeve_voice_profiles import GPU_PRESET
from tools.maeve_voice_session import DELIVERY, VoiceStop


_POLL = 0.05
_MAX_TEXT = 16_000
_MAX_SLICES = 128
_MAX_AUDIO_ITEMS = 2048   # queued audio chunks (about 20 minutes of speech)
_SENTENCE_GAP = 0.12      # pause between streamed sentences


class StreamingSpeech:
    """One reply's FIFO speech pipeline. Call finish only after the reply succeeds."""

    def __init__(self, preset, cancel_event, *, on_play=None, device=None, volume=100):
        self._preset = preset
        self._on_play = on_play
        self._device = device
        self._volume = volume
        self._stop = Event()
        self._cancel = VoiceStop(self._stop, cancel_event)
        self._inputs = Queue(maxsize=_MAX_SLICES)
        self._waves = Queue(maxsize=2 if preset != GPU_PRESET else _MAX_AUDIO_ITEMS)
        self._inputs_done = Event()
        self._render_done = Event()
        self._started = Event()
        self._lock = Lock()
        self._error = None
        self._accepted_chars = 0
        self._overflow = False
        self._played = False
        self._scratch = None
        self._threads = ()

    @property
    def started(self) -> bool:
        """A slice began playback. Callers can use this to avoid replaying a partial reply."""
        return self._started.is_set()

    def __enter__(self):
        if self._scratch is not None or self._stop.is_set():
            raise RuntimeError("This speech pipeline has already been used.")
        self._scratch = TemporaryDirectory(prefix="speech-", dir=audio.pocket_speech.ROOT / "data")
        try:
            for name, target in (("Maeve speech synthesis", self._synthesize), ("Maeve speech playback", self._play)):
                worker = Thread(target=target, name=name, daemon=True)
                worker.start()
                self._threads += (worker,)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_exc):
        try:
            self.abort()
        finally:
            if self._scratch is not None:
                self._scratch.cleanup()
                self._scratch = None

    def offer(self, text, delivery=None) -> bool:
        """Queue an available slice without waiting on synthesis or playback."""
        line = " ".join(text.split())
        if not line or self._cancel.is_set() or self._inputs_done.is_set() or self._overflow:
            return False
        if self._scratch is None:
            raise RuntimeError("Enter the speech pipeline before offering text.")
        if self._accepted_chars + len(line) <= _MAX_TEXT:
            if not isinstance(delivery, str) or delivery not in DELIVERY:
                delivery = "neutral"
            try:
                self._inputs.put_nowait((line, delivery))
            except Full:
                pass
            else:
                self._accepted_chars += len(line)
                return True
        self._overflow = True
        return False

    def finish(self) -> bool:
        """Drain every accepted slice and report completed playback."""
        self._inputs_done.set()
        self._join()
        if self._error is not None:
            raise RuntimeError(f"Local voice playback failed. {self._error}") from self._error
        if self._cancel.is_set():
            return False
        if self._overflow:
            raise RuntimeError("The reply exceeded the amount of text the voice pipeline can hold.")
        return self._played

    def abort(self) -> None:
        """Stop renderer and speaker, leaving the caller's cancellation event untouched."""
        self._stop.set()
        self._join()

    def _join(self):
        for worker in self._threads:
            worker.join()

    def _fail(self, error):
        with self._lock:
            if not self._cancel.is_set():
                self._error = error
                self._stop.set()

    def _put_wave(self, path):
        while not self._cancel.is_set():
            try:
                self._waves.put(path, timeout=_POLL)
            except Full:
                continue
            return True
        return False

    def _synthesize(self):
        folder = Path(self._scratch.name)
        index = 0
        try:
            while not self._cancel.is_set():
                try:
                    line, delivery = self._inputs.get(timeout=_POLL)
                except Empty:
                    if self._inputs_done.is_set():
                        break
                    continue
                if self._preset == GPU_PRESET:
                    streamed = audio.stream_gpu(line, self._cancel,
                                                lambda pcm, rate: self._put_wave(("pcm", pcm, rate)),
                                                delivery=delivery)
                    if streamed is not None:  # None: no GPU voice could start, so this slice uses the fallback
                        if not streamed:
                            if not self._cancel.is_set():
                                raise RuntimeError("The synthesizer produced no speech.")
                            break
                        if not self._put_wave(("gap",)):
                            break
                        continue
                output = folder / f"slice-{index}.wav"
                if not audio.render_wave(line, self._preset, output, self._cancel, delivery=delivery):
                    if not self._cancel.is_set():
                        raise RuntimeError("The synthesizer produced no speech.")
                    break
                if not self._put_wave(output):
                    break
                index += 1
        except Exception as error:
            self._fail(error)
        finally:
            self._render_done.set()

    def _mark_started(self):
        if not self._started.is_set():
            self._started.set()
            if self._on_play is not None:
                self._on_play()

    def _play(self):
        player = audio.PcmPlayer(self._cancel, on_play=self._mark_started, device=self._device, volume=self._volume)
        try:
            while not self._cancel.is_set():
                try:
                    path = self._waves.get(timeout=_POLL)
                except Empty:
                    if self._render_done.is_set():
                        break
                    continue
                if isinstance(path, tuple):  # streamed audio from her GPU voice
                    if path[0] == "gap":
                        played = player.silence(_SENTENCE_GAP)
                    else:
                        played = player.write(path[1], path[2])
                    if not played:
                        if not self._cancel.is_set():
                            raise RuntimeError("The speaker did not finish the audio.")
                        break
                    self._played = True
                    continue
                player.close(drain=True)  # a whole WAV slice (fallback voice) plays after what was streamed
                try:
                    played = audio.play_wave(path, self._cancel, on_play=self._mark_started,
                                             device=self._device, volume=self._volume)
                finally:
                    path.unlink(missing_ok=True)
                if not played:
                    if not self._cancel.is_set():
                        raise RuntimeError("The speaker did not finish the audio slice.")
                    break
                self._played = True
        except Exception as error:
            self._fail(error)
        finally:
            player.close(drain=not self._cancel.is_set())

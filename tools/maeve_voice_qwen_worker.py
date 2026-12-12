"""Maeve's own voice: a long-running Qwen3-TTS 0.6B Base process on the GPU (faster-qwen3-tts, CUDA graphs).

The user picked this on 2026-12-12 (voice lab round 4, "r4-b"): it clones his chosen clip
runtime/maeve-voice/maeve-voice/original-pick.wav with its exact words (reference.txt), measured closest to that clip,
and starts speaking in about 0.3 s. Started by tools/maeve_voice_gpu.py with Maeve's bundled Python; it adds the
qwen-live-env packages itself, so the folder works wherever MaeveAI lives.

It loads the model once (the speaker prompt is cached after the warm-up) and answers one JSON request per line:

  {"id": 1, "text": "...", "stream": true, "rate": 1.0}
  -> {"id": 1, "pcm": "<base64 16-bit mono>", "sr": 24000}   (one line per chunk, about 0.7 s of audio each)
  -> {"id": 1, "ok": true, "seconds": 3.2, "render_s": 0.9, "first_s": 0.3}

  {"id": 2, "text": "...", "output": "C:/.../slice.wav", "rate": 1.0}
  -> {"id": 2, "ok": true, "seconds": 3.2, "render_s": 0.9}

  {"cancel": 1}  stops request 1 between chunks; it then answers {"id": 1, "ok": false, "cancelled": true}.

Replies go to the original stdout only; anything the libraries print goes to stderr (the client logs it).
"""

import base64
import json
import os
from pathlib import Path
from queue import Queue
import site
import subprocess
import sys
from threading import Event, Lock, Thread
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from maeve_voice_gpu_worker import pieces  # noqa: E402  same sentence splitting as the Chatterbox worker

ROOT = Path(__file__).resolve().parents[1]
VOICE = ROOT / "runtime" / "maeve-voice"
ENV_PACKAGES = VOICE / "qwen-live-env" / "Lib" / "site-packages"
MODEL = VOICE / "qwen-small"
PROFILE = VOICE / "maeve-voice"
FFMPEG = ROOT / "ai-toolkit" / ".ffmpeg" / "bin" / "ffmpeg.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CHUNK_FRAMES = 8      # codec frames per streamed chunk (12 per second): about 0.67 s of audio
GAP_SECONDS = 0.14    # pause between pieces of a long text
LANGUAGE = "English"


def load_profile():
    """Her clip and its exact words (ICL cloning), plus an optional pitch shift (0: the clone matches by itself)."""
    settings = json.loads((PROFILE / "voice.json").read_text(encoding="utf-8"))
    qwen = settings.get("qwen", {})
    reference = PROFILE / qwen.get("reference", "original-pick.wav")
    words = PROFILE / qwen.get("reference_text", "reference.txt")
    if not reference.is_file() or not words.is_file():
        raise FileNotFoundError(f"Maeve's voice clip or its words are missing in {PROFILE}")
    return str(reference), words.read_text(encoding="utf-8").strip(), float(qwen.get("pitch_semitones", 0.0))


class Tempo:
    """Delivery pacing (and an optional pitch shift) applied while streaming, through one FFmpeg pipe per request."""

    def __init__(self, sample_rate, rate, semitones, on_output):
        ratio = 2 ** (semitones / 12)
        filters = f"atempo={rate / ratio:.5f}"
        if abs(semitones) >= 0.05:
            filters = f"asetrate={round(sample_rate * ratio)},aresample={sample_rate}," + filters
        self.process = subprocess.Popen(
            [str(FFMPEG), "-nostdin", "-loglevel", "error", "-f", "f32le", "-ar", str(sample_rate), "-ac", "1",
             "-i", "pipe:0", "-af", filters, "-flush_packets", "1", "-f", "s16le", "pipe:1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=NO_WINDOW, bufsize=0,
        )

        def read():  # hands audio on the moment FFmpeg has it
            while True:
                block = self.process.stdout.read(4800)
                if not block:
                    break
                on_output(block)

        self.reader = Thread(target=read, daemon=True)
        self.reader.start()

    def feed(self, samples):
        self.process.stdin.write(samples.astype("float32").tobytes())
        self.process.stdin.flush()

    def close(self):
        """End the pipe and wait until the rest of the audio has been handed on."""
        try:
            self.process.stdin.close()
        except OSError:
            pass
        self.reader.join(30)
        self.process.wait(10)

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()


def main():
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    sending = Lock()

    def send(**message):
        with sending:
            replies.write(json.dumps(message) + "\n")
            replies.flush()

    started = time.perf_counter()
    try:
        if not ENV_PACKAGES.is_dir() or not (MODEL / "model.safetensors").is_file():
            raise FileNotFoundError("Maeve's Qwen voice (qwen-live-env / qwen-small) is not installed.")
        before = list(sys.path)
        site.addsitedir(str(ENV_PACKAGES))
        added = [entry for entry in sys.path if entry not in before]
        sys.path[:] = added + before  # the engine's own packages win over the bundled Python's
        os.environ.update(HF_HOME=str(VOICE / "qwen-cache"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                          HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
        import numpy as np
        import soundfile
        import torch

        if not torch.cuda.is_available():
            raise RuntimeError("No CUDA GPU is available for Maeve's voice.")
        from faster_qwen3_tts import FasterQwen3TTS

        reference, reference_text, semitones = load_profile()
        model = FasterQwen3TTS.from_pretrained(str(MODEL), device="cuda", dtype=torch.bfloat16)
        voice = dict(language=LANGUAGE, ref_audio=reference, ref_text=reference_text)
        # Warm-up: captures the CUDA graphs and caches her speaker prompt, so the first real sentence starts fast.
        for _ in model.generate_voice_clone_streaming(text="Mm, hello there.", chunk_size=CHUNK_FRAMES, **voice):
            pass
        torch.cuda.synchronize()
    except Exception as error:  # report any start-up failure to the client, which falls back to the next engine
        send(ready=False, error=f"{type(error).__name__}: {error}")
        return 1
    send(ready=True, load_s=round(time.perf_counter() - started, 2), pid=os.getpid(),
         vram_gb=round(torch.cuda.max_memory_reserved() / 2**30, 2), engine="qwen-small")

    requests = Queue()
    cancelled = set()
    cancel_lock = Lock()

    def read_requests():
        for line in sys.stdin:
            try:
                request = json.loads(line)
            except ValueError:
                continue
            if "cancel" in request:
                with cancel_lock:
                    cancelled.add(request["cancel"])
                continue
            requests.put(request)
            if request.get("quit"):
                return
        requests.put({"quit": True})

    Thread(target=read_requests, name="requests", daemon=True).start()

    def is_cancelled(ident):
        with cancel_lock:
            return ident in cancelled

    while True:
        request = requests.get()
        if request.get("quit"):
            break
        ident = request.get("id")
        tempo = None
        try:
            text = " ".join(str(request["text"]).split())
            if not text:
                raise ValueError("There is no text to speak.")
            rate = min(1.3, max(0.7, float(request.get("rate", 1.0))))
            stream = bool(request.get("stream"))
            output = None if stream else Path(request["output"])
            began = time.perf_counter()
            first = None
            sample_rate = 24000
            collected = []
            total_samples = 0
            stopped = False

            emitting = Lock()

            def emit(pcm):  # called from this loop, or from FFmpeg's reader thread when pacing
                with emitting:
                    emit_locked(pcm)

            def emit_locked(pcm):
                nonlocal first, total_samples
                if not pcm:
                    return
                total_samples += len(pcm) // 2
                if stream:
                    if first is None:
                        first = time.perf_counter() - began
                    send(id=ident, pcm=base64.b64encode(pcm).decode("ascii"), sr=sample_rate)
                else:
                    collected.append(pcm)

            def to_pcm(samples):
                return (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()

            shaped = abs(rate - 1.0) >= 0.005 or abs(semitones) >= 0.05
            if shaped:  # start FFmpeg now, so its start-up overlaps the first chunk's generation
                tempo = Tempo(sample_rate, rate, semitones, emit)
            with torch.inference_mode():
                for index, piece in enumerate(pieces(text)):
                    if is_cancelled(ident):
                        stopped = True
                        break
                    gap = index > 0  # a short pause before each later piece of a long text
                    for audio, sample_rate, _ in model.generate_voice_clone_streaming(
                            text=piece, chunk_size=CHUNK_FRAMES, **voice):
                        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
                        if gap:
                            samples = np.concatenate([np.zeros(int(GAP_SECONDS * sample_rate), np.float32), samples])
                            gap = False
                        if shaped:
                            tempo.feed(samples)
                        else:
                            emit(to_pcm(samples))
                        if is_cancelled(ident):
                            stopped = True
                            break
                    if stopped:
                        break
            if stopped:
                send(id=ident, ok=False, cancelled=True)
                continue
            if tempo is not None:
                tempo.close()
                tempo = None
            if not stream:
                soundfile.write(str(output), np.frombuffer(b"".join(collected), dtype="<i2"), sample_rate,
                                subtype="PCM_16")
            reply = dict(id=ident, ok=True, seconds=round(total_samples / sample_rate, 3),
                         render_s=round(time.perf_counter() - began, 3))
            if first is not None:
                reply["first_s"] = round(first, 3)
            send(**reply)
        except Exception as error:
            send(id=ident, ok=False, error=f"{type(error).__name__}: {error}")
        finally:
            if tempo is not None:
                tempo.kill()
            with cancel_lock:
                cancelled.discard(ident)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

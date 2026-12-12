"""Maeve's own voice: a long-running Chatterbox Turbo process on the GPU.

Started by tools/maeve_voice_gpu.py with Maeve's bundled Python. It adds the chatterbox-env packages itself, so the
folder works wherever MaeveAI lives (the PC or the laptop copy). It loads the model once, caches the voice
conditioning from runtime/maeve-voice/maeve-voice/reference.wav, then answers one JSON request per line on stdin:

  {"id": 1, "text": "...", "output": "C:/.../slice.wav", "rate": 1.0}
  -> {"id": 1, "ok": true, "seconds": 3.2, "render_s": 0.9}

Replies go to the original stdout only; anything the libraries print goes to stderr (the client logs it).
"""

import json
import os
from pathlib import Path
import re
import site
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
VOICE = ROOT / "runtime" / "maeve-voice"
ENV_PACKAGES = VOICE / "chatterbox-env" / "Lib" / "site-packages"
MODEL = VOICE / "chatterbox-turbo"
PROFILE = VOICE / "maeve-voice"
FFMPEG = ROOT / "ai-toolkit" / ".ffmpeg" / "bin" / "ffmpeg.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


MAX_PIECE = 280  # characters Turbo is given at once; longer text is spoken sentence by sentence
GAP_SECONDS = 0.14


def pieces(text):
    """Split long text at sentence ends (then commas, then spaces) into pieces of at most MAX_PIECE characters."""
    if len(text) <= MAX_PIECE:
        return [text]
    parts, current = [], ""
    for sentence in re.split(r"(?<=[.!?…])\s+", text):
        while len(sentence) > MAX_PIECE:
            cut = max(sentence.rfind(", ", 0, MAX_PIECE), sentence.rfind(" ", 0, MAX_PIECE))
            cut = cut if cut > 40 else MAX_PIECE
            parts.append(sentence[:cut + 1].strip())
            sentence = sentence[cut + 1:].strip()
        if current and len(current) + 1 + len(sentence) > MAX_PIECE:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return [part for part in parts if part]


def load_profile():
    settings = json.loads((PROFILE / "voice.json").read_text(encoding="utf-8"))
    reference = PROFILE / settings.get("reference", "reference.wav")
    if not reference.is_file():
        raise FileNotFoundError(f"Maeve's voice reference is missing: {reference}")
    return reference, float(settings.get("pitch_semitones", 0.0))


def shape(audio, sample_rate, output, semitones, rate):
    """Pitch-match to the reference (tempo kept) and apply the delivery rate, writing 16-bit PCM."""
    import numpy as np
    import soundfile

    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if abs(semitones) < 0.05 and abs(rate - 1.0) < 0.005:
        soundfile.write(str(output), audio, sample_rate, subtype="PCM_16")
        return
    ratio = 2 ** (semitones / 12)
    tempo = rate / ratio
    filters = f"asetrate={round(sample_rate * ratio)},aresample={sample_rate},atempo={tempo:.5f}"
    subprocess.run(
        [str(FFMPEG), "-nostdin", "-loglevel", "error", "-y", "-f", "f32le", "-ar", str(sample_rate), "-ac", "1",
         "-i", "-", "-af", filters, "-c:a", "pcm_s16le", str(output)],
        input=audio.tobytes(), check=True, timeout=60, creationflags=NO_WINDOW,
    )


def main():
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def send(**message):
        replies.write(json.dumps(message) + "\n")
        replies.flush()

    started = time.perf_counter()
    try:
        if not ENV_PACKAGES.is_dir() or not MODEL.is_dir():
            raise FileNotFoundError("Maeve's GPU voice engine (chatterbox-env / chatterbox-turbo) is not installed.")
        before = list(sys.path)
        site.addsitedir(str(ENV_PACKAGES))
        added = [entry for entry in sys.path if entry not in before]
        sys.path[:] = added + before  # the engine's own packages win over the bundled Python's (e.g. Pillow)
        os.environ.update(HF_HOME=str(VOICE / "chatterbox-cache"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                          HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
        import torch

        if not torch.cuda.is_available():
            raise RuntimeError("No CUDA GPU is available for Maeve's voice.")
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        reference, semitones = load_profile()
        model = ChatterboxTurboTTS.from_local(MODEL, "cuda")
        model.prepare_conditionals(str(reference))
        model.generate("Mm, hello there.")  # warm-up: the first call is slow
    except Exception as error:  # report any start-up failure to the client, which falls back to Pocket
        send(ready=False, error=f"{type(error).__name__}: {error}")
        return 1
    send(ready=True, load_s=round(time.perf_counter() - started, 2), pid=os.getpid(),
         vram_gb=round(torch.cuda.max_memory_reserved() / 2**30, 2))

    for line in sys.stdin:
        try:
            request = json.loads(line)
        except ValueError:
            continue
        if request.get("quit"):
            break
        ident = request.get("id")
        try:
            text = " ".join(str(request["text"]).split())
            output = Path(request["output"])
            rate = min(1.3, max(0.7, float(request.get("rate", 1.0))))
            if not text:
                raise ValueError("There is no text to speak.")
            began = time.perf_counter()
            import numpy as np

            audio = []
            with torch.inference_mode():
                for piece in pieces(text):
                    if audio:
                        audio.append(np.zeros(int(GAP_SECONDS * model.sr), dtype=np.float32))
                    audio.append(model.generate(piece).squeeze(0).cpu().numpy().astype(np.float32))
            shape(np.concatenate(audio), model.sr, output, semitones, rate)
            import soundfile

            seconds = soundfile.info(str(output)).duration
            send(id=ident, ok=True, seconds=round(seconds, 3), render_s=round(time.perf_counter() - began, 3))
        except Exception as error:
            send(id=ident, ok=False, error=f"{type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

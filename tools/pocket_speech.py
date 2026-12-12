"""Render and play a reply through the installed Pocket TTS CPU runtime."""

import os
from pathlib import Path
import subprocess
import tempfile
import time
import wave
import winsound

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime/maeve-voice"
FFMPEG = ROOT / "ai-toolkit/.ffmpeg/bin/ffmpeg.exe"
PRESETS = ("warm", "eve", "alba", "azelma")


def executable():
    builds = (RUNTIME / "pocket").glob("pocket-tts-*-x86_64-pc-windows-msvc/pocket-tts.exe")
    return next(iter(sorted(builds, reverse=True)), None)


def _run(command, error_message, env=None):
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
        encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        try:
            _, error = process.communicate(timeout=90)
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            process.kill()
            process.communicate()
            raise
        if process.returncode:
            raise RuntimeError(error.strip() or error_message)


def _synthesize(text, voice, output, temperature=None):
    binary = executable()
    if binary is None:
        raise FileNotFoundError("Pocket TTS is unavailable in the project voice runtime.")
    env = dict(
        os.environ, HF_HOME=str(RUNTIME / "pocket-cache"),
        HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
    )
    command = [
        str(binary), "generate", "--quiet", "--language", "english_2026-04",
        "--voice", voice, "--text", text, "--output-path", str(output.resolve()),
    ]
    if temperature is not None:
        command += ["--temperature", str(temperature)]
    _run(command, "Pocket TTS could not generate the reply.", env=env)


def _shape_warm_voice(source, output, rate=1.0):
    try:
        with wave.open(str(source), "rb") as audio:
            sample_rate = audio.getframerate()
    except (EOFError, wave.Error) as error:
        raise RuntimeError("Pocket TTS returned an invalid WAV file.") from error
    # Lower Eve by about a semitone and slow her delivery by about 8%.
    filters = f"asetrate={round(sample_rate * 0.94)},aresample={sample_rate},atempo={0.98 * rate:.4f}"
    _run([
        str(FFMPEG), "-nostdin", "-loglevel", "error", "-y", "-i", str(source),
        "-af", filters, "-c:a", "pcm_s16le", str(output),
    ], "FFmpeg could not shape the Pocket TTS reply.")


def render(text, voice, output, *, rate=1.0, temperature=None):
    if voice == "warm" and FFMPEG.is_file():
        with tempfile.TemporaryDirectory(dir=output.parent) as directory:
            source = Path(directory) / "eve.wav"
            _synthesize(text, "eve", source, temperature)
            _shape_warm_voice(source, output, rate)
    elif rate != 1.0 and FFMPEG.is_file():
        with tempfile.TemporaryDirectory(dir=output.parent) as directory:
            source = Path(directory) / "voice.wav"
            _synthesize(text, voice, source, temperature)
            _run([str(FFMPEG), "-nostdin", "-loglevel", "error", "-y", "-i", str(source),
                  "-af", f"atempo={rate}", "-c:a", "pcm_s16le", str(output)],
                 "FFmpeg could not adjust the Pocket TTS speaking rate.")
    else:
        _synthesize(text, "eve" if voice == "warm" else voice, output, temperature)
    try:
        with wave.open(str(output), "rb") as audio:
            seconds = audio.getnframes() / audio.getframerate()
    except (EOFError, wave.Error) as error:
        raise RuntimeError("Pocket TTS returned an invalid WAV file.") from error
    if seconds <= 0:
        raise RuntimeError("Pocket TTS returned an empty WAV file.")
    return seconds


def speak(text, voice):
    with tempfile.TemporaryDirectory(dir=ROOT / "data") as directory:
        output = Path(directory) / "reply.wav"
        seconds = render(text, voice, output)
        winsound.PlaySound(str(output), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        try:
            time.sleep(seconds)
        finally:
            winsound.PlaySound(None, 0)

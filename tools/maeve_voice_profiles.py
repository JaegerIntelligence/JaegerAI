"""Maeve's voices for the picker: her own GPU voice ("maeve") first, then the stock Pocket TTS voices."""

from pathlib import Path


VOICE_PROFILES = {
    # Her own voice (2026-12-12): Qwen3-TTS 0.6B Base on the GPU cloning the user's pick
    # runtime/maeve-voice/maeve-voice/original-pick.wav, streamed as it is made. Falls back to Chatterbox Turbo, then
    # Pocket "warm", then Windows by itself when the GPU voice can't run (tools/maeve_voice_gpu, maeve_voice_playback).
    "maeve": ("Maeve", "Her own voice: low, smoky and warm, close and intimate. Starts speaking almost at once. "
                       "Uses the graphics card."),
    "velvet": ("Velvet", "Clear, relaxed delivery with an even pace."),
    "sweet": ("Sweet", "Brighter delivery with a gentle lilt."),
    "midnight": ("Midnight", "Velvet's voice with a slower pace and slightly lower pitch."),
}
AUDITION_TEXT = (
    "Hi, I'm Maeve. I'm glad you're here. Tell me what's on your mind, and we'll take it from there. "
    "We can go at your pace."
)
_STOCK_PRESETS = {"velvet": "eve", "sweet": "alba", "midnight": "warm"}
GPU_PRESET = "maeve"
GPU_FALLBACK = "warm"  # the Pocket voice closest to hers
_AUDITIONS = Path(__file__).resolve().parents[1] / "assets" / "voice-auditions"


def pocket_preset(profile_name: str) -> str:
    """Resolve picker names while allowing the existing voice presets (her GPU voice maps to its Pocket fallback)."""
    if profile_name == GPU_PRESET:
        return GPU_FALLBACK
    return _STOCK_PRESETS.get(profile_name, profile_name)


def audition_path(profile_name: str) -> Path | None:
    """Return the bundled sample for a known profile when available."""
    if profile_name in VOICE_PROFILES:
        path = _AUDITIONS / f"{profile_name}.wav"
        if path.is_file():
            return path
    return None

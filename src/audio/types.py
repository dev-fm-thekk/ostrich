"""Shared types and configuration for the Ostrich audio input pipeline."""

from dataclasses import dataclass
from typing import Literal

AudioError = Literal[
    "too_short",
    "no_speech",
    "mic_unavailable",
    "ptt_unavailable",
    "stt_error",
]


@dataclass(frozen=True)
class AudioConfig:
    """Configuration for push-to-talk capture and local STT."""

    sample_rate: int = 16_000
    channels: int = 1
    ptt_key: str = "KEY_F9"
    ptt_backend: Literal[
        "auto", "hyprland", "sway", "portal", "gnome", "evdev", "socket", "terminal"
    ] = "auto"
    socket_path: str = "/tmp/ostrich-audio-ptt.sock"
    min_duration_ms: int = 150
    max_duration_ms: int = 15_000
    pre_roll_ms: int = 100
    rms_threshold: float = 0.005
    stt_engine: Literal["whisper", "parakeet"] = "whisper"
    model_size: str = "small.en"
    device: Literal["auto", "cpu", "cuda"] = "cpu"
    compute_type: Literal["int8", "float16", "auto"] = "int8"
    cpu_threads: int = 0
    language: str = "en"
    task: Literal["transcribe", "translate"] = "transcribe"
    initial_prompt: str | None = (
        "UI voice command: open, click, type, press, scroll, close, save."
    )


@dataclass(frozen=True)
class AudioCommand:
    """Transcribed voice command emitted by the audio pipeline."""

    text: str
    raw_text: str
    language: str
    confidence: float
    duration_ms: int
    stt_ms: int
    timestamp: float
    ok: bool = True
    error: AudioError | None = None

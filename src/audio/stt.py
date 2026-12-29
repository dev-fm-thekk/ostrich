"""Local Speech-to-Text (STT) engines (faster-whisper & Parakeet via sherpa-onnx)."""

import math
import os
from pathlib import Path
import string
from typing import Protocol

import numpy as np

from audio.types import AudioConfig

_PUNCT_ONLY = set(string.punctuation)

_PARAKEET_MODEL_REPOS: dict[str, tuple[str, int]] = {
    # alias -> (huggingface_repo_id, feature_dim)
    "parakeet-110m-int8": (
        "scottyeager/sherpa-onnx-nemo-parakeet-tdt-transducer-110m-en-int8",
        80,
    ),
    "base.en": (
        "scottyeager/sherpa-onnx-nemo-parakeet-tdt-transducer-110m-en-int8",
        80,
    ),
}


class STTEngine(Protocol):
    """Port for local speech-to-text backends."""

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> tuple[str, float, str]:
        """Return (raw_text, confidence_0_to_1, language_code)."""
        ...


def normalize_text(raw: str) -> str:
    """Collapse whitespace and discard punctuation-only noise."""
    cleaned = " ".join(raw.split()).strip()
    non_space = "".join(cleaned.split())
    if not non_space or all(ch in _PUNCT_ONLY for ch in non_space):
        return ""
    return cleaned


class FasterWhisperSTT:
    """Pre-loaded CTranslate2 Whisper adapter tuned for < 1s command latency."""

    def __init__(self, config: AudioConfig) -> None:
        from faster_whisper import WhisperModel

        self.config = config
        threads = config.cpu_threads or min(6, os.cpu_count() or 4)
        self._model = WhisperModel(
            config.model_size,
            device=config.device,
            compute_type=config.compute_type,
            cpu_threads=threads,
        )

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> tuple[str, float, str]:
        """Transcribe 16 kHz mono float32 audio and return (raw_text, confidence, language)."""
        if sample_rate != 16_000:
            raise ValueError(f"Expected 16000 Hz audio for Whisper, got {sample_rate} Hz")

        if audio.size == 0:
            return ("", 0.0, self.config.language)

        pcm = audio.astype(np.float32, copy=False)
        segments_iter, info = self._model.transcribe(
            pcm,
            language=self.config.language,
            task=self.config.task,
            beam_size=1,
            vad_filter=False,
            condition_on_previous_text=False,
            without_timestamps=True,
            initial_prompt=self.config.initial_prompt,
        )

        # faster-whisper returns a generator; iterating executes inference.
        segments = list(segments_iter)
        if not segments:
            detected_lang = getattr(info, "language", None) or self.config.language
            return ("", 0.0, detected_lang)

        raw_text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        probs = [min(1.0, max(0.0, math.exp(seg.avg_logprob))) for seg in segments]
        confidence = sum(probs) / len(probs)
        detected_lang = getattr(info, "language", None) or self.config.language
        return (raw_text, confidence, detected_lang)


class ParakeetSTT:
    """Pre-loaded NVIDIA Parakeet TDT adapter using sherpa-onnx (INT8 CPU)."""

    def __init__(self, config: AudioConfig, recognizer: object | None = None) -> None:
        self.config = config
        if recognizer is not None:
            self._recognizer = recognizer
            return

        from huggingface_hub import snapshot_download
        import sherpa_onnx

        repo_id, feature_dim = _PARAKEET_MODEL_REPOS.get(
            config.model_size,
            (config.model_size, 80),
        )
        model_dir = Path(
            snapshot_download(
                repo_id=repo_id,
                allow_patterns=["*.onnx", "tokens.txt"],
            )
        )
        encoder = self._find_file(model_dir, "encoder.int8.onnx", "encoder.onnx")
        decoder = self._find_file(model_dir, "decoder.int8.onnx", "decoder.onnx")
        joiner = self._find_file(model_dir, "joiner.int8.onnx", "joiner.onnx")
        tokens = model_dir / "tokens.txt"
        if not tokens.exists():
            raise FileNotFoundError(f"Missing tokens.txt in {model_dir}")

        threads = config.cpu_threads or min(6, os.cpu_count() or 4)
        provider = "cuda" if config.device == "cuda" else "cpu"
        self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(encoder),
            decoder=str(decoder),
            joiner=str(joiner),
            tokens=str(tokens),
            num_threads=threads,
            sample_rate=config.sample_rate,
            feature_dim=feature_dim,
            decoding_method="greedy_search",
            model_type="nemo_transducer",
            provider=provider,
        )

    @staticmethod
    def _find_file(model_dir: Path, preferred: str, fallback: str) -> Path:
        pref_path = model_dir / preferred
        if pref_path.exists():
            return pref_path
        fb_path = model_dir / fallback
        if fb_path.exists():
            return fb_path
        raise FileNotFoundError(
            f"Neither {preferred!r} nor {fallback!r} found in {model_dir}"
        )

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> tuple[str, float, str]:
        """Transcribe 16 kHz mono float32 audio and return (raw_text, confidence, language)."""
        if sample_rate != 16_000:
            raise ValueError(f"Expected 16000 Hz audio for Parakeet, got {sample_rate} Hz")

        if audio.size == 0:
            return ("", 0.0, self.config.language)

        pcm = audio.astype(np.float32, copy=False)
        stream = self._recognizer.create_stream()
        stream.accept_waveform(sample_rate, pcm)
        self._recognizer.decode_stream(stream)
        raw_text = str(getattr(stream.result, "text", "")).strip()
        confidence = 1.0 if raw_text else 0.0
        return (raw_text, confidence, self.config.language)


def create_stt(config: AudioConfig) -> STTEngine:
    """Instantiate the configured local STT adapter."""
    if config.stt_engine == "whisper":
        return FasterWhisperSTT(config)
    if config.stt_engine == "parakeet":
        return ParakeetSTT(config)
    raise ValueError(f"Unsupported stt_engine: {config.stt_engine!r}")

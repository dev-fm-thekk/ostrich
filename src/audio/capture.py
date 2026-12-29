"""Microphone capture with pre-warmed stream and pre-roll ring buffer."""

from collections import deque
import threading
from typing import Any, Protocol

import numpy as np


class AudioCapture(Protocol):
    """Port for microphone audio capture backends."""

    def open(self) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> np.ndarray: ...
    def close(self) -> None: ...


def compute_rms(audio: np.ndarray) -> float:
    """Return root-mean-square energy of a 1D float32 audio buffer."""
    if audio.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))


def duration_ms(audio: np.ndarray, sample_rate: int) -> int:
    """Return duration of a 1D audio buffer in milliseconds."""
    if sample_rate <= 0 or audio.size == 0:
        return 0
    return int(round((audio.size / sample_rate) * 1000))


class SoundDeviceCapture:
    """Pre-warmed 16 kHz mono microphone capture using PortAudio/PipeWire."""

    def __init__(
        self,
        sample_rate: int = 16_000,
        channels: int = 1,
        pre_roll_ms: int = 100,
        max_duration_ms: int = 15_000,
        blocksize: int = 512,
        device: int | str | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self.max_samples = int(sample_rate * (max_duration_ms / 1000))
        self.blocksize = blocksize
        self.device = device

        pre_roll_samples = int(sample_rate * (pre_roll_ms / 1000))
        pre_roll_chunks = max(1, (pre_roll_samples + blocksize - 1) // blocksize)
        self._pre_roll: deque[np.ndarray] = deque(maxlen=pre_roll_chunks)

        self._lock = threading.Lock()
        self._recording = False
        self._frames: list[np.ndarray] = []
        self._captured_samples = 0
        self._stream: Any = None

    def _callback(
        self,
        indata: np.ndarray,
        frames: int,
        time_info: Any,
        status: Any,
    ) -> None:
        """PortAudio callback running on the audio thread."""
        del frames, time_info, status
        # Copy because PortAudio reuses `indata` between callbacks.
        mono = indata[:, 0].copy()
        with self._lock:
            if not self._recording:
                self._pre_roll.append(mono)
                return
            if self._captured_samples < self.max_samples:
                self._frames.append(mono)
                self._captured_samples += mono.size

    def open(self) -> None:
        """Open and start the persistent InputStream."""
        if self._stream is not None:
            return
        import sounddevice as sd

        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="float32",
            blocksize=self.blocksize,
            device=self.device,
            callback=self._callback,
        )
        self._stream.start()

    def start(self) -> None:
        """Begin buffering audio frames, seeded with the pre-roll window."""
        self.open()
        with self._lock:
            self._frames = list(self._pre_roll)
            self._captured_samples = sum(chunk.size for chunk in self._frames)
            self._pre_roll.clear()
            self._recording = True

    def stop(self) -> np.ndarray:
        """Stop recording and return contiguous float32 mono PCM audio."""
        with self._lock:
            self._recording = False
            chunks = self._frames
            self._frames = []
            self._captured_samples = 0

        if not chunks:
            return np.zeros(0, dtype=np.float32)

        audio = np.concatenate(chunks).astype(np.float32, copy=False)
        if audio.size > self.max_samples:
            audio = audio[: self.max_samples]
        return audio

    def close(self) -> None:
        """Stop and release the PortAudio stream."""
        with self._lock:
            self._recording = False
            self._frames.clear()
            self._pre_roll.clear()
            self._captured_samples = 0

        if self._stream is not None:
            try:
                self._stream.stop()
            finally:
                self._stream.close()
                self._stream = None

    def __enter__(self) -> "SoundDeviceCapture":
        self.open()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

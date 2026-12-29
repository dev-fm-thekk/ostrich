"""AudioPipeline facade, factory, and CLI runner for live voice-to-text."""

import argparse
from collections.abc import Iterator
import time
from typing import Protocol

from audio.capture import AudioCapture, SoundDeviceCapture, compute_rms, duration_ms
from audio.ptt import (
    GnomePTT,
    HyprlandPTT,
    PTTListener,
    PortalPTT,
    SwayPTT,
    TerminalPTT,
    create_ptt,
    evdev_key_to_hypr,
)
from audio.stt import STTEngine, create_stt, normalize_text
from audio.types import AudioCommand, AudioConfig


class AudioInput(Protocol):
    """Port exposed by the audio module to ui/agent."""

    def listen_once(self) -> AudioCommand: ...
    def stream(self) -> Iterator[AudioCommand]: ...
    def close(self) -> None: ...


class AudioPipeline:
    """Orchestrates push-to-talk triggering, mic capture, guards, and STT."""

    def __init__(
        self,
        config: AudioConfig,
        capture: AudioCapture,
        ptt: PTTListener,
        stt: STTEngine,
    ) -> None:
        self.config = config
        self.capture = capture
        self.ptt = ptt
        self.stt = stt
        self._closed = False

    def listen_once(self) -> AudioCommand:
        """Wait for one push-to-talk utterance and return an AudioCommand."""
        self.ptt.wait_press()
        self.capture.start()
        try:
            self.ptt.wait_release()
        finally:
            pcm = self.capture.stop()

        ended_at = time.time()
        dur_ms = duration_ms(pcm, self.config.sample_rate)

        if dur_ms < self.config.min_duration_ms:
            return AudioCommand(
                text="",
                raw_text="",
                language=self.config.language,
                confidence=0.0,
                duration_ms=dur_ms,
                stt_ms=0,
                timestamp=ended_at,
                ok=False,
                error="too_short",
            )

        if compute_rms(pcm) < self.config.rms_threshold:
            return AudioCommand(
                text="",
                raw_text="",
                language=self.config.language,
                confidence=0.0,
                duration_ms=dur_ms,
                stt_ms=0,
                timestamp=ended_at,
                ok=False,
                error="no_speech",
            )

        t0 = time.perf_counter()
        try:
            raw_text, confidence, language = self.stt.transcribe(
                pcm, self.config.sample_rate
            )
        except Exception:
            stt_ms = int(round((time.perf_counter() - t0) * 1000))
            return AudioCommand(
                text="",
                raw_text="",
                language=self.config.language,
                confidence=0.0,
                duration_ms=dur_ms,
                stt_ms=stt_ms,
                timestamp=ended_at,
                ok=False,
                error="stt_error",
            )

        stt_ms = int(round((time.perf_counter() - t0) * 1000))
        text = normalize_text(raw_text)
        if not text:
            return AudioCommand(
                text="",
                raw_text=raw_text,
                language=language,
                confidence=confidence,
                duration_ms=dur_ms,
                stt_ms=stt_ms,
                timestamp=ended_at,
                ok=False,
                error="no_speech",
            )

        return AudioCommand(
            text=text,
            raw_text=raw_text,
            language=language,
            confidence=confidence,
            duration_ms=dur_ms,
            stt_ms=stt_ms,
            timestamp=ended_at,
            ok=True,
            error=None,
        )

    def stream(self) -> Iterator[AudioCommand]:
        """Yield AudioCommand results continuously until closed."""
        while not self._closed:
            yield self.listen_once()

    def close(self) -> None:
        """Release PTT listener and microphone resources."""
        self._closed = True
        try:
            self.ptt.close()
        finally:
            self.capture.close()

    def __enter__(self) -> "AudioPipeline":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def create(config: AudioConfig | None = None) -> AudioPipeline:
    """Build and warm up a ready-to-use AudioPipeline."""
    cfg = config or AudioConfig()
    capture = SoundDeviceCapture(
        sample_rate=cfg.sample_rate,
        channels=cfg.channels,
        pre_roll_ms=cfg.pre_roll_ms,
        max_duration_ms=cfg.max_duration_ms,
    )
    capture.open()
    try:
        ptt = create_ptt(cfg)
    except Exception:
        capture.close()
        raise

    try:
        stt = create_stt(cfg)
    except Exception:
        ptt.close()
        capture.close()
        raise

    return AudioPipeline(config=cfg, capture=capture, ptt=ptt, stt=stt)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ostrich Push-to-Talk Audio Capture & Local STT Prototype"
    )
    parser.add_argument(
        "--backend",
        choices=[
            "auto",
            "hyprland",
            "sway",
            "portal",
            "gnome",
            "evdev",
            "socket",
            "terminal",
        ],
        default="auto",
        help="Push-to-talk trigger backend (default: auto)",
    )
    parser.add_argument(
        "--key",
        default="KEY_F9",
        help="evdev key code for hold-to-talk (default: KEY_F9)",
    )
    parser.add_argument(
        "--engine",
        choices=["whisper", "parakeet"],
        default="whisper",
        help="STT engine backend (default: whisper)",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Model name/repo (default: small.en for whisper, parakeet-110m-int8 for parakeet)",
    )
    parser.add_argument(
        "--device",
        choices=["cpu", "cuda", "auto"],
        default="cpu",
        help="Inference device (default: cpu)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Capture and transcribe a single utterance, then exit",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    model_size = args.model or (
        "parakeet-110m-int8" if args.engine == "parakeet" else "small.en"
    )
    cfg = AudioConfig(
        ptt_backend=args.backend,
        ptt_key=args.key,
        stt_engine=args.engine,
        model_size=model_size,
        device=args.device,
    )
    print(
        f"Loading STT engine='{cfg.stt_engine}' model='{cfg.model_size}' "
        f"({cfg.device}/{cfg.compute_type}) with ptt_backend='{cfg.ptt_backend}'..."
    )
    with create(cfg) as pipeline:
        ptt_name = type(pipeline.ptt).__name__
        if isinstance(pipeline.ptt, (HyprlandPTT, SwayPTT, PortalPTT)):
            hint = f"Hold {evdev_key_to_hypr(cfg.ptt_key)} anywhere to speak"
        elif isinstance(pipeline.ptt, GnomePTT):
            hint = (
                f"Press {evdev_key_to_hypr(cfg.ptt_key)} anywhere to start/stop "
                "recording (toggle)"
            )
        elif isinstance(pipeline.ptt, TerminalPTT):
            hint = "Press Enter in this terminal to start/stop recording"
        else:
            hint = f"Hold {cfg.ptt_key} to speak"
        print(f"Ready [{ptt_name}]. {hint} (Ctrl+C to quit).")
        try:
            if args.once:
                cmd = pipeline.listen_once()
                _print_command(cmd)
            else:
                for cmd in pipeline.stream():
                    _print_command(cmd)
        except KeyboardInterrupt:
            print("\nStopped.")


def _print_command(cmd: AudioCommand) -> None:
    if cmd.ok:
        print(
            f"[OK] stt={cmd.stt_ms}ms dur={cmd.duration_ms}ms "
            f"conf={cmd.confidence:.2f} lang={cmd.language} -> {cmd.text!r}"
        )
    else:
        print(
            f"[SKIP:{cmd.error}] stt={cmd.stt_ms}ms dur={cmd.duration_ms}ms"
        )


if __name__ == "__main__":
    main()

"""Live test of the router and both adapters: real Wikipedia, Settings and Calculator.

    PYTHONPATH=src .venv/bin/python src/test/test.py

It takes over the screen: it opens windows, switches between them and splits the
screen. Do not use the computer while it runs. Close other Chrome windows first.
Results are written to src/test/output.md after every prompt, so a run you stop
half way still leaves them. Expect several minutes on a slow machine.

A prompt passes when it went to the expected side AND the verifier node passed it.
The verifier sees that something changed, not that it was the right thing, so
read the "element" column before trusting a PASS.
"""

from __future__ import annotations

import re
import resource
import tempfile
import time
from datetime import datetime
from pathlib import Path

from ui.agent.agent import Agent, Result
from ui.agent.nodes import describe
from ui.agent.workflow import load_model
from ui.backend.types import ActionResult

OUTPUT = Path(__file__).resolve().with_name("output.md")

# (what is tested, expected side, prompt). Sides alternate, so every step switches.
PROMPTS = [
    ("open site", "browser", "open en.wikipedia.org"),
    ("open app", "desktop", "open Settings"),
    ("type", "browser", 'type "Ostrich" in the Wikipedia search box'),
    ("click", "desktop", "click the search button in Settings"),
    ("click", "browser", "click the search button on Wikipedia"),
    ("open app", "desktop", "open Calculator"),
    ("scroll", "browser", "scroll down on Wikipedia"),
    ("click", "desktop", "click the 7 button in Calculator"),
    ("click", "browser", "click the View history link on Wikipedia"),
    ("scroll", "desktop", "scroll down in Settings"),
    ("scroll", "browser", "scroll to the bottom on Wikipedia"),
    ("window switch", "desktop", "switch to Settings"),
    ("scroll", "browser", "scroll to the top on Wikipedia"),
    ("screen split", "desktop", "split Settings and Chrome"),
    ("click", "browser", "click the Talk link on Wikipedia"),
    ("window switch", "desktop", "switch to Calculator"),
    ("unclear target", "desktop", "scroll down"),  # names neither: should stay on the desktop
]
STEPS = ("route", "switch", "observe", "focus", "locate", "execute", "verify")

# The agent can pick the wrong element on a real app, so these are never pressed.
_RISKY = re.compile(r"log ?in|log ?out|sign|create account|donate|edit|publish|save|upload|"
                    r"delete|remove|reset|erase|install|restart|shut ?down|power|suspend", re.I)


def guard(ui) -> None:
    """Block risky names, and every switch and checkbox so no setting changes."""
    inner = ui.executor

    class Guarded:
        def __getattr__(self, name):
            action = getattr(inner, name)
            if name not in ("click", "type", "select"):
                return action

            def guarded(el, *args, **kw):
                toggles = ui.target == "linux" and ("toggle" in el.actions or name == "select")
                if toggles or _RISKY.search(el.name_norm):
                    return ActionResult(False, "guard", "blocked")
                return action(el, *args, **kw)

            return guarded

    ui.executor = Guarded()


def passed(expected: str, done: Result) -> bool:
    return done.route.target == expected and done.ok


def cell(value) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def seconds(ms: int | None) -> str:
    return "-" if ms is None else f"{ms / 1000:.2f}"


def report(rows: list[tuple[str, str, str, Result]], load_s: float, finished: bool) -> str:
    done = [r for *_, r in rows]
    routed = sum(expected == r.route.target for _, expected, _, r in rows)
    ok = sum(passed(expected, r) for _, expected, _, r in rows)
    total = sum(r.timings_ms["total"] for r in done)
    switches = sum(a.route.target != b.route.target for a, b in zip(done, done[1:]))
    lines = ["# Router and adapter test", "",
             f"Run: {datetime.now():%Y-%m-%d %H:%M}" + ("" if finished else " (not finished)"), "",
             "| Metric | Value |", "|---|---|",
             f"| Prompts run | {len(rows)}/{len(PROMPTS)} |",
             f"| Passed (right side and verifier PASS) | {ok}/{len(rows)} |",
             f"| Routed to the expected side | {routed}/{len(rows)} |",
             f"| Adapter switches | {switches} |",
             f"| Model load (s) | {load_s:.1f} |",
             f"| Total prompt time (s) | {total / 1000:.1f} |",
             f"| Mean per prompt (s) | {total / 1000 / max(len(rows), 1):.1f} |",
             f"| Peak memory of the agent process, without Chrome (MB) | "
             f"{resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} |", "",
             "## Results", "",
             "| # | Tests | Prompt | Expected | Routed (source, p) | Element | Verifier | Result |",
             "|---|---|---|---|---|---|---|---|"]
    for n, (what, expected, prompt, r) in enumerate(rows, 1):
        check = r.state.trace.get("verifier", {})
        how = r.route.source + ("" if r.route.confidence is None
                                else f", {r.route.choice} {r.route.confidence:.2f}")
        values = (n, what, prompt, expected, f"{r.route.target} ({how})",
                  describe(r.state.element) if r.state.element else "-",
                  ("PASS: " if r.ok else "FAIL: ") + (check.get("reason") or r.state.reason),
                  "PASS" if passed(expected, r) else "FAIL")
        lines.append("| " + " | ".join(map(cell, values)) + " |")
    lines += ["", "## Processing time per step (s)", "",
              "`-` means the prompt did not use that step. Scroll, open and window commands "
              "skip locate. `switch` includes starting the browser the first time.", "",
              "| # | " + " | ".join(STEPS) + " | total |", "|" + "---|" * (len(STEPS) + 2)]
    for n, r in enumerate(done, 1):
        values = [n, *(seconds(r.timings_ms.get(s)) for s in STEPS), seconds(r.timings_ms["total"])]
        lines.append("| " + " | ".join(map(str, values)) + " |")
    means = []
    for step in STEPS:
        used = [r.timings_ms[step] for r in done if step in r.timings_ms]
        means.append(seconds(sum(used) // len(used)) if used else "-")
    lines.append("| mean | " + " | ".join(means) + f" | {seconds(total // max(len(done), 1))} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    started = time.monotonic()
    model = load_model(desktop=True)
    load_s = time.monotonic() - started
    rows = []
    with tempfile.TemporaryDirectory() as profile:
        agent = Agent(model, guard=guard, profile_dir=profile)
        try:
            for what, expected, prompt in PROMPTS:
                print(f"\n> [{expected}] {prompt}", flush=True)
                done = agent.run(prompt)
                rows.append((what, expected, prompt, done))
                print(f"  {'PASS' if passed(expected, done) else 'FAIL'}: {done.route.target}, "
                      f"{done.state.reason} ({done.timings_ms['total'] / 1000:.1f}s)")
                OUTPUT.write_text(report(rows, load_s, len(rows) == len(PROMPTS)))
                time.sleep(1)
        finally:
            agent.close()
    print(f"\nwritten to {OUTPUT}")


if __name__ == "__main__":
    main()
"""Unit tests for the Ostrich audio pipeline using fake ports/adapters."""

import os
import subprocess
import threading
import time
import unittest
from unittest import mock

import numpy as np

from audio.capture import compute_rms, duration_ms
from audio.main import AudioPipeline
from audio.ptt import (
    GnomePTT,
    HyprlandPTT,
    SocketPTT,
    SwayPTT,
    TerminalPTT,
    create_ptt,
    evdev_key_to_hypr,
    ptt_command,
    send_ptt_signal,
)
from audio.stt import ParakeetSTT, create_stt, normalize_text
from audio.types import AudioConfig


class FakeCapture:
    def __init__(self, buffer: np.ndarray) -> None:
        self._buffer = buffer
        self.started = False
        self.closed = False

    def open(self) -> None:
        return None

    def start(self) -> None:
        self.started = True

    def stop(self) -> np.ndarray:
        return self._buffer

    def close(self) -> None:
        self.closed = True


class FakePTT:
    def wait_press(self) -> float:
        return 1.0

    def wait_release(self) -> float:
        return 2.0

    def close(self) -> None:
        return None


class FakeSTT:
    def __init__(self, text: str = "  Click   Save  ", raise_exc: bool = False) -> None:
        self.text = text
        self.raise_exc = raise_exc
        self.calls = 0

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> tuple[str, float, str]:
        self.calls += 1
        if self.raise_exc:
            raise RuntimeError("boom")
        return (self.text, 0.92, "en")


class AudioPipelineTests(unittest.TestCase):
    def test_normalize_text(self) -> None:
        self.assertEqual(normalize_text("  Open   Firefox \n "), "Open Firefox")
        self.assertEqual(normalize_text(". . . ."), "")
        self.assertEqual(normalize_text("   "), "")

    def test_too_short_guard_skips_stt(self) -> None:
        cfg = AudioConfig(min_duration_ms=150)
        short_pcm = np.ones(800, dtype=np.float32) * 0.1  # 50 ms at 16 kHz
        stt = FakeSTT()
        pipe = AudioPipeline(cfg, FakeCapture(short_pcm), FakePTT(), stt)

        cmd = pipe.listen_once()
        self.assertFalse(cmd.ok)
        self.assertEqual(cmd.error, "too_short")
        self.assertEqual(stt.calls, 0)

    def test_silence_guard_skips_stt(self) -> None:
        cfg = AudioConfig(rms_threshold=0.01)
        silent_pcm = np.zeros(16_000, dtype=np.float32)  # 1000 ms silence
        stt = FakeSTT()
        pipe = AudioPipeline(cfg, FakeCapture(silent_pcm), FakePTT(), stt)

        cmd = pipe.listen_once()
        self.assertFalse(cmd.ok)
        self.assertEqual(cmd.error, "no_speech")
        self.assertEqual(stt.calls, 0)

    def test_valid_speech_returns_normalized_command(self) -> None:
        cfg = AudioConfig()
        speech_pcm = np.ones(16_000, dtype=np.float32) * 0.05  # 1000 ms
        stt = FakeSTT(text="  Open   Settings  ")
        pipe = AudioPipeline(cfg, FakeCapture(speech_pcm), FakePTT(), stt)

        cmd = pipe.listen_once()
        self.assertTrue(cmd.ok)
        self.assertIsNone(cmd.error)
        self.assertEqual(cmd.text, "Open Settings")
        self.assertEqual(cmd.raw_text, "  Open   Settings  ")
        self.assertEqual(cmd.duration_ms, 1000)
        self.assertAlmostEqual(cmd.confidence, 0.92)
        self.assertEqual(stt.calls, 1)

    def test_stt_exception_returns_stt_error(self) -> None:
        cfg = AudioConfig()
        speech_pcm = np.ones(16_000, dtype=np.float32) * 0.05
        pipe = AudioPipeline(cfg, FakeCapture(speech_pcm), FakePTT(), FakeSTT(raise_exc=True))

        cmd = pipe.listen_once()
        self.assertFalse(cmd.ok)
        self.assertEqual(cmd.error, "stt_error")

    def test_compute_rms_and_duration(self) -> None:
        buf = np.ones(4000, dtype=np.float32) * 0.25
        self.assertAlmostEqual(compute_rms(buf), 0.25, places=5)
        self.assertEqual(duration_ms(buf, 16_000), 250)

    def test_socket_ptt_roundtrip(self) -> None:
        sock_path = "/tmp/ostrich-unit-test-ptt.sock"
        ptt = SocketPTT(sock_path)
        try:
            def _send() -> None:
                time.sleep(0.02)
                send_ptt_signal("start", sock_path)
                time.sleep(0.02)
                send_ptt_signal("stop", sock_path)

            threading.Thread(target=_send, daemon=True).start()
            t0 = ptt.wait_press()
            t1 = ptt.wait_release()
            self.assertGreater(t1, t0)
        finally:
            ptt.close()

    def test_evdev_key_to_hypr(self) -> None:
        self.assertEqual(evdev_key_to_hypr("KEY_F9"), "F9")
        self.assertEqual(evdev_key_to_hypr("KEY_RIGHTCTRL"), "Control_R")
        self.assertEqual(evdev_key_to_hypr("F10"), "F10")

    def test_hyprland_ptt_binds_and_unbinds(self) -> None:
        calls: list[list[str]] = []

        def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        sock_path = "/tmp/ostrich-unit-test-hypr.sock"
        with mock.patch("audio.ptt.shutil.which", return_value="/usr/bin/ostrich-ptt"):
            ptt = HyprlandPTT(key_name="KEY_F9", socket_path=sock_path, runner=fake_runner)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][:3], ["hyprctl", "keyword", "bind"])
        self.assertIn(", F9, exec,", calls[0][3])
        self.assertIn("/usr/bin/ostrich-ptt start", calls[0][3])
        self.assertEqual(calls[1][:3], ["hyprctl", "keyword", "bindr"])
        self.assertIn("/usr/bin/ostrich-ptt stop", calls[1][3])

        ptt.close()
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[2], ["hyprctl", "keyword", "unbind", ", F9"])

    def test_hyprland_ptt_falls_back_to_lua_eval_on_hyprland_057(self) -> None:
        calls: list[list[str]] = []

        def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            if cmd[:2] == ["hyprctl", "keyword"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="unknown request\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

        sock_path = "/tmp/ostrich-unit-test-hypr-lua.sock"
        with mock.patch("audio.ptt.shutil.which", return_value="/usr/bin/ostrich-ptt"):
            ptt = HyprlandPTT(key_name="KEY_F9", socket_path=sock_path, runner=fake_runner)
        self.assertTrue(ptt._use_lua)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0][:3], ["hyprctl", "keyword", "bind"])
        self.assertEqual(calls[1][:2], ["hyprctl", "eval"])
        self.assertIn('hl.bind("F9", hl.dsp.exec_cmd(', calls[1][2])
        self.assertIn("/usr/bin/ostrich-ptt start", calls[1][2])
        self.assertEqual(calls[2][:2], ["hyprctl", "eval"])
        self.assertIn("/usr/bin/ostrich-ptt stop", calls[2][2])
        self.assertIn("{ release = true }", calls[2][2])

        ptt.close()
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[3], ["hyprctl", "eval", 'hl.unbind("F9")'])

    def test_portal_ptt_session_bind_and_signals(self) -> None:
        from collections import deque
        from contextlib import contextmanager
        from types import SimpleNamespace

        from jeepney import HeaderFields, MessageType

        from audio.ptt import PortalPTT

        class FakeConn:
            unique_name = ":1.42"

            def __init__(self) -> None:
                self.calls: list[str] = []
                self.closed = False
                self._session = "/org/freedesktop/portal/desktop/session/1_42/s1"

            def send_and_get_reply(self, msg: object) -> object:
                member = msg.header.fields.get(HeaderFields.member)
                self.calls.append(member)
                self._last_msg = msg
                return SimpleNamespace(
                    header=SimpleNamespace(message_type=MessageType.method_return, fields={}),
                    body=(),
                )

            @contextmanager
            def filter(self, rule: object, *, queue: object = None, bufsize: int = 1):
                del queue, bufsize
                self._active_member = rule.header_fields.get("member")
                yield deque()

            def recv_until_filtered(self, queue: object, *, timeout: float | None = None):
                del queue, timeout
                if self._active_member == "Response":
                    if self.calls[-1] == "CreateSession":
                        return SimpleNamespace(
                            body=(0, {"session_handle": ("s", self._session)})
                        )
                    return SimpleNamespace(body=(0, {}))
                return SimpleNamespace(body=(self._session, "ostrich-ptt", 123, {}))

            def close(self) -> None:
                self.closed = True

        conn = FakeConn()
        ptt = PortalPTT(key_name="KEY_F9", connection=conn)
        self.assertEqual(ptt.trigger, "F9")
        self.assertEqual(conn.calls, ["AddMatch", "AddMatch", "CreateSession", "BindShortcuts"])
        t0 = ptt.wait_press()
        t1 = ptt.wait_release()
        self.assertGreaterEqual(t1, t0)
        ptt.close()
        self.assertEqual(conn.calls[-1], "Close")
        self.assertTrue(conn.closed)

    def test_ptt_command_prefers_ostrich_ptt_binary(self) -> None:
        with mock.patch("audio.ptt.shutil.which", return_value="/usr/bin/ostrich-ptt"):
            cmd = ptt_command("toggle", "/tmp/test.sock")
        self.assertEqual(cmd, "/usr/bin/ostrich-ptt toggle /tmp/test.sock")

    def test_sway_ptt_binds_and_unbinds(self) -> None:
        calls: list[list[str]] = []

        def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        sock_path = "/tmp/ostrich-unit-test-sway.sock"
        with mock.patch("audio.ptt.shutil.which", return_value="/usr/bin/ostrich-ptt"):
            ptt = SwayPTT(key_name="KEY_F9", socket_path=sock_path, runner=fake_runner)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][:4], ["swaymsg", "bindsym", "--no-repeat", "F9"])
        self.assertIn("start", calls[0][5])
        self.assertEqual(calls[1][:4], ["swaymsg", "bindsym", "--release", "F9"])
        self.assertIn("stop", calls[1][5])

        ptt.close()
        self.assertEqual(
            calls[2:],
            [
                ["swaymsg", "unbindsym", "--no-repeat", "F9"],
                ["swaymsg", "unbindsym", "--release", "F9"],
            ],
        )

    def test_gnome_ptt_preserves_existing_custom_keybindings(self) -> None:
        existing_path = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"
        ptt_path = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/ostrich-ptt/"
        stored: list[str] = [existing_path]
        calls: list[list[str]] = []

        def fake_runner(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            if cmd[:2] == ["gsettings", "get"]:
                return subprocess.CompletedProcess(cmd, 0, stdout=repr(stored), stderr="")
            if cmd[:4] == ["gsettings", "set", "org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings"]:
                import ast

                stored[:] = ast.literal_eval(cmd[4])
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        sock_path = "/tmp/ostrich-unit-test-gnome.sock"
        with mock.patch("audio.ptt.shutil.which", return_value="/usr/bin/ostrich-ptt"):
            ptt = GnomePTT(key_name="KEY_F9", socket_path=sock_path, runner=fake_runner)
        self.assertTrue(ptt.is_toggle)
        self.assertEqual(stored, [existing_path, ptt_path])
        self.assertTrue(
            any("toggle /tmp/ostrich-unit-test-gnome.sock" in " ".join(c) for c in calls)
        )

        ptt.close()
        self.assertEqual(stored, [existing_path])

    def test_auto_backend_tries_portal_then_gnome_then_terminal(self) -> None:
        fake_gnome = mock.MagicMock()
        with (
            mock.patch.dict(
                os.environ,
                {
                    "XDG_CURRENT_DESKTOP": "ubuntu:GNOME",
                    "DBUS_SESSION_BUS_ADDRESS": "unix:path=/tmp/fake-bus",
                },
                clear=True,
            ),
            mock.patch("audio.ptt.EvdevPTT", side_effect=PermissionError("no input")),
            mock.patch("audio.ptt.PortalPTT", side_effect=PermissionError("denied")),
            mock.patch("audio.ptt.shutil.which", return_value="/usr/bin/gsettings"),
            mock.patch("audio.ptt.GnomePTT", return_value=fake_gnome) as gnome_cls,
        ):
            ptt = create_ptt(AudioConfig(ptt_backend="auto"))
            self.assertIs(ptt, fake_gnome)
            gnome_cls.assert_called_once()

    def test_auto_backend_falls_back_to_terminal_when_no_hypr_or_evdev(self) -> None:
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch("audio.ptt.EvdevPTT", side_effect=PermissionError("no input")),
        ):
            ptt = create_ptt(AudioConfig(ptt_backend="auto"))
            self.assertIsInstance(ptt, TerminalPTT)
            ptt.close()

    def test_parakeet_stt_transcribe_with_fake_recognizer(self) -> None:
        from types import SimpleNamespace

        class FakeStream:
            def __init__(self) -> None:
                self.sample_rate = 0
                self.samples = None
                self.result = SimpleNamespace(text="  Open Firefox. ")

            def accept_waveform(self, sample_rate: int, audio: np.ndarray) -> None:
                self.sample_rate = sample_rate
                self.samples = audio

        class FakeRecognizer:
            def __init__(self) -> None:
                self.decoded = False

            def create_stream(self) -> FakeStream:
                return FakeStream()

            def decode_stream(self, stream: FakeStream) -> None:
                self.decoded = True
                self.last_stream = stream

        rec = FakeRecognizer()
        stt = ParakeetSTT(AudioConfig(stt_engine="parakeet"), recognizer=rec)
        text, conf, lang = stt.transcribe(np.ones(1600, dtype=np.float32) * 0.1, 16_000)
        self.assertTrue(rec.decoded)
        self.assertEqual(rec.last_stream.sample_rate, 16_000)
        self.assertEqual(text, "Open Firefox.")
        self.assertEqual(conf, 1.0)
        self.assertEqual(lang, "en")

    def test_create_stt_selects_parakeet(self) -> None:
        cfg = AudioConfig(stt_engine="parakeet", model_size="parakeet-110m-int8")
        with mock.patch("audio.stt.ParakeetSTT") as cls:
            create_stt(cfg)
            cls.assert_called_once_with(cfg)


if __name__ == "__main__":
    unittest.main()

"""Micro op workflow of the agent: locate -> execute -> verify, decided by Laya.

Run from the project root:

    .venv/bin/python -m ui.agent.workflow                 # demo page, scored
    .venv/bin/python -m ui.agent.workflow --headless
    .venv/bin/python -m ui.agent.workflow --url example.com 'click "More information"'
    .venv/bin/python -m ui.agent.workflow --desktop 'open Text Editor' 'write "milk" in the note'

With --desktop the agent acts on the window you switch to, never on the one it
was started from. "open <app name>" launches an installed app. It does not ask
before risky actions.

Scrolling and window handling are done directly, without the model:
"scroll down", "scroll to the bottom", "switch to chrome", "next window",
"tile chrome left", "move window to the top right quarter", "left three quarters",
"maximize", "split chrome and terminal".

Put the text to type or select in double quotes inside the instruction.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
import time

from ui.backend.locator.common import build_fingerprint
from ui.backend.main import UI
from ui.backend.windows import WindowError, Windows
from ui.agent.commands import command, match_window
from ui.agent.nodes import State, describe, executor_node, locator_node, verifier_node

DEMO_PAGE = """<!doctype html><title>Laya demo</title>
<style>body{font:18px sans-serif;margin:32px}input,select,button{font:inherit;margin:6px}</style>
<h1>Contact form</h1>
<label>Name <input id=name></label><br>
<label>Email <input id=email></label><br>
<label>Country <select id=country><option>India</option><option>Japan</option></select></label><br>
<label><input type=checkbox id=news> Subscribe to newsletter</label><br>
<button onclick="out.textContent='Message sent'">Send message</button>
<button onclick="out.textContent='Form cleared'">Clear form</button>
<p id=out></p>"""

# (instruction, element it should pick, action it should pick)
DEMO_STEPS = [
    ('enter "Asha" as the name', "Name", "type"),
    ('type "asha@example.com" in the email field', "Email", "type"),
    ('choose "Japan" as the country', "Country", "select"),
    ("subscribe to the newsletter", "Subscribe to newsletter", "click"),
    ("send the message", "Send message", "click"),
]


_OPEN = re.compile(r"\s*open\s+(.+?)\s*$", re.IGNORECASE)
FOCUS_TIMEOUT_S = 30


class Desktop:
    """Remembers which app the agent may act on."""

    def __init__(self, ui: UI) -> None:
        self.ui = ui
        self.home = ui.locator.active_pid()  # where the command was typed
        self.target: int | None = None
        self.exclude: set[int] = set()  # apps never acted on, e.g. the agent's own browser
        self.windows = Windows()
        try:
            self.home_window = next((w.id for w in self.windows.list() if w.focus), None)
        except WindowError:
            self.home_window = None

    def activate_target(self) -> None:
        """Bring the target app forward again, e.g. after you typed in the terminal."""
        if self.target is None or self.ui.locator.active_pid() == self.target:
            return
        try:
            mine = [w for w in self.windows.list() if w.pid == self.target]
            if mine:
                self.windows.activate(mine[-1])
        except WindowError:
            pass  # no window extension: the user switches by hand

    def wait(self) -> bool:
        """Wait for the target app to be active. The first one seen becomes the target."""
        self.activate_target()
        deadline = time.monotonic() + FOCUS_TIMEOUT_S
        asked = False
        while True:
            pid = self.ui.locator.active_pid()
            if pid is not None and pid != self.home and pid not in self.exclude \
                    and self.target in (None, pid):
                self.target = pid
                return True
            if time.monotonic() >= deadline:
                return False
            if not asked:
                print("  waiting -> switch to the window to act on")
                asked = True
            time.sleep(0.3)

    def _app_window(self, name: str):
        try:
            return match_window(name, [w for w in self.windows.list() if w.pid not in self.exclude],
                                titles=False)
        except WindowError:
            return None

    def open(self, instruction: str) -> State | None:
        """Launch an app for "open <name>". None if no installed app has that name."""
        found = _OPEN.match(instruction)
        if not found:
            return None
        name = found.group(1).strip('"')
        before = self.ui.locator.active_pid()
        if not self.ui.executor.open(name).ok:
            return None  # e.g. "open the file menu": leave it to the model
        self.target = None
        state = State(instruction)
        deadline = time.monotonic() + FOCUS_TIMEOUT_S
        while True:
            window = self._app_window(name)
            pid = self.ui.locator.active_pid()
            changed = pid not in (before, None, self.home) and pid not in self.exclude
            # A new window is listed by GNOME before accessibility reports it, so
            # keep waiting until the active app is the one that was asked for.
            state.ok = changed if window is None else (
                pid == window.pid or (changed and window.focus))
            if state.ok or time.monotonic() >= deadline:
                break
            if window is not None:  # GNOME does not always bring a running app forward
                try:
                    self.windows.activate(window)
                except WindowError:
                    pass
            time.sleep(0.3)
        if state.ok:
            self.target = pid
        state.reason = "app window is active" if state.ok else "launched, but no new window became active"
        print(f"  open    -> {name}\n  verify  -> {'PASS' if state.ok else 'FAIL'}: {state.reason}")
        return state


def load_model(desktop: bool = False):
    """Load Laya. With `desktop`, also make the system PyGObject importable."""
    os.environ.setdefault("HF_HUB_OFFLINE", "1")  # weights are already downloaded
    # A venv that includes system packages lets an old system SciPy break Laya's import.
    sys.path[:] = [p for p in sys.path if not p.endswith("dist-packages")]
    import laya

    model = laya.Agent(device="cpu")
    # PyGObject is a system package. Add it only now: building the model imports SciPy.
    if desktop:
        sys.path.append("/usr/lib/python3/dist-packages")
    return model


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def run_step(instruction: str, ui: UI, model, attempts: int = 1,
             on_attempt=None) -> tuple[State, State]:
    """Run one instruction. Returns (first attempt, last attempt)."""
    state = State(instruction)
    first = None
    for _ in range(attempts):
        started = time.monotonic()
        state = locator_node(State(instruction, tried=state.tried), ui, model)
        timings = state.trace["timings_ms"] = {"locate": _ms(started)}
        if state.element is not None:
            print(f"  locate  -> {describe(state.element)}  (p={state.element_confidence:.2f})")
            started = time.monotonic()
            state = executor_node(state, ui, model)
            timings["execute"] = _ms(started)
            print(f"  execute -> {state.action}  (p={state.action_confidence:.2f}) "
                  f"{'ok' if state.result.ok else state.result.error}")
            started = time.monotonic()
            state = verifier_node(state, ui, model)
            timings["verify"] = _ms(started)
            said = "" if state.laya_verdict is None else f"  (Laya thinks done: {state.laya_verdict:.2f})"
            print(f"  verify  -> {'PASS' if state.ok else 'FAIL'}: {state.reason}{said}")
        else:
            print(f"  locate  -> {state.reason}")
        first = first or state
        if on_attempt:
            on_attempt(state)
        if state.ok or state.element is None:
            break
        state.tried.add(build_fingerprint(state.element))
    return first, state


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("instructions", nargs="*", help="steps to run, in order")
    parser.add_argument("--url", help="page to act on instead of the demo page")
    parser.add_argument("--desktop", action="store_true", help="act on Linux apps, not a web page")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--attempts", type=int, default=1,
                        help="on failure, try the next element (a wrong click is not undone)")
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()
    if args.url and not args.instructions:
        parser.error("--url needs at least one instruction")
    if args.desktop and (args.url or args.headless or not args.instructions):
        parser.error("--desktop needs instructions and takes neither --url nor --headless")

    started = time.monotonic()
    model = load_model(args.desktop)
    print(f"Laya loaded in {time.monotonic() - started:.1f}s")

    steps = [(text, None, None) for text in args.instructions] or DEMO_STEPS
    elements = actions = passed = graded = 0
    with tempfile.TemporaryDirectory() as profile:
        if args.desktop:
            ui = UI("linux")
        else:
            ui = UI("browser", profile_dir=profile, headless=args.headless)
        try:
            desktop = Desktop(ui) if args.desktop else None
            if desktop:
                pass
            elif args.url:
                opened = ui.executor.open(args.url)
                if not opened.ok:
                    raise SystemExit(f"could not open {args.url}: {opened.error}")
            else:
                ui.locator.page.set_content(DEMO_PAGE)
            for instruction, wanted_element, wanted_action in steps:
                print(f"\n> {instruction}")
                started = time.monotonic()
                opened = command(instruction, ui, desktop)
                if opened:
                    first = last = opened
                elif desktop and not desktop.wait():
                    print("  stopped -> the window to act on is not active")
                    break
                else:
                    first, last = run_step(instruction, ui, model, args.attempts)
                print(f"  {time.monotonic() - started:.1f}s")
                passed += last.ok
                if wanted_element:
                    graded += 1
                    right_element = bool(first.element) and first.element.name_norm == wanted_element
                    elements += right_element
                    actions += right_element and first.action == wanted_action
                    if not right_element:
                        print(f'  wrong element: expected "{wanted_element}"')
                time.sleep(args.delay)
        finally:
            ui.close()

    print(f"\nVerifier passed {passed}/{len(steps)} steps")
    if graded:
        print(f"Laya's first choice: element right {elements}/{graded}, "
              f"element and action right {actions}/{graded}")


if __name__ == "__main__":
    main()

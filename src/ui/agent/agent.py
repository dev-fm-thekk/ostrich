"""One agent for web pages and desktop apps: each instruction is routed by Laya.

    PYTHONPATH=src .venv/bin/python -m ui.agent.agent 'open wikipedia.org' 'open Calculator'

Actions are real and are not confirmed first.
"""

from __future__ import annotations

import argparse
import re
import time
from dataclasses import dataclass, field
from typing import Any

from ui.agent.commands import command, is_window_command, match_window, parse_scroll
from ui.agent.nodes import State, command_verifier_node
from ui.agent.router import Route, Target, route
from ui.agent.workflow import Desktop, load_model, run_step
from ui.backend.main import UI
from ui.backend.windows import FULL, WindowError

# "... in Settings", "... on Wikipedia": says where, not what to act on.
_IN_APP = re.compile(r"\s+(?:in|on) (?:the )?([\w ]+?)(?: app| window)?\s*$", re.IGNORECASE)
_ON_WEB = re.compile(r"\s+(?:on (?:the )?wikipedia(?: page)?|in the browser|"
                     r"on the (?:web ?)?page)\s*$", re.IGNORECASE)


@dataclass
class Result:
    instruction: str
    route: Route
    state: State  # the last attempt; its trace holds the verifier node's output
    timings_ms: dict[str, int] = field(default_factory=dict)  # per step, and "total"
    attempts: list[State] = field(default_factory=list)  # every try, the last one included

    @property
    def ok(self) -> bool:
        """What the verifier node said."""
        return bool(self.state.trace.get("verifier", {}).get("ok"))


class Agent:
    """The common interface: `run` an instruction, whichever side it belongs to."""

    def __init__(self, model: Any, *, attempts: int = 1, guard=None,
                 browser: UI | None = None, desktop: Desktop | None = None,
                 **browser_kw: Any) -> None:
        """`guard(ui)` may wrap a new UI's executor. `browser_kw` goes to the browser."""
        self.model, self.attempts, self.guard = model, attempts, guard
        self.browser_kw = browser_kw
        self.current: Target | None = None
        self.dry = False  # route and locate, but skip commands and leave actions to the guard
        self._browser = browser
        self._browser_window = None
        # Made now, while the terminal has focus, so it is never the target.
        self.desktop = desktop or Desktop(self._make("linux"))

    def _make(self, target: str, **kw: Any) -> UI:
        ui = UI(target, **kw)
        if self.guard:
            self.guard(ui)
        return ui

    def ui(self, target: Target) -> UI:
        """That side's UI, brought forward. Starts the browser if it has to."""
        return self._show_browser() if target == "browser" else self.desktop.ui

    def close(self) -> None:
        if self._browser is not None:
            self._browser.close()

    def _windows(self) -> list:
        try:
            return self.desktop.windows.list()
        except WindowError:
            return []  # no window extension: the browser still works through the DOM

    def _show_browser(self) -> UI:
        """The browser UI, started on first use and brought to the front."""
        new = self._browser is None
        before = {w.id for w in self._windows()} if new else set()
        if new:
            self._browser = self._make("browser", **self.browser_kw)
        if new and not self.browser_kw.get("headless"):
            self._browser.locator.page  # starts Chrome
            deadline = time.monotonic() + 10
            while before and self._browser_window is None and time.monotonic() < deadline:
                self._browser_window = next(
                    (w for w in self._windows()
                     if w.id not in before and "chrome" in w.app.lower()), None)
                time.sleep(0.2)
        if self._browser_window is not None:
            self.desktop.exclude.add(self._browser_window.pid)
            try:
                if new:  # wide layout: a narrow window hides the search box
                    self.desktop.windows.place(self._browser_window, FULL)
                else:
                    self.desktop.windows.activate(self._browser_window)
            except WindowError:
                pass
        return self._browser

    def _route(self, instruction: str) -> Route:
        if is_window_command(instruction, self.desktop):
            return Route("desktop", "window")
        return route(instruction, self.model, self.current)

    def _strip_place(self, instruction: str, target: Target) -> str:
        """Drop "in Settings" or "on Wikipedia", switching to that app's window."""
        if target == "browser":
            return _ON_WEB.sub("", instruction)
        found = _IN_APP.search(instruction)
        if not found:
            return instruction
        window = match_window(found.group(1), self._windows(), titles=False)
        if window is None or window.pid in self.desktop.exclude:
            return instruction
        self.desktop.target = window.pid
        return instruction[:found.start()]

    def run(self, instruction: str) -> Result:
        timings: dict[str, int] = {}
        started = mark = time.monotonic()

        def lap(step: str) -> None:
            nonlocal mark
            now = time.monotonic()
            timings[step] = int((now - mark) * 1000)
            mark = now

        chosen = Route(self.current or "desktop", "none")
        attempts: list[State] = []
        try:
            chosen = self._route(instruction)
            lap("route")
            state = self._perform(instruction, chosen, lap, timings, attempts)
            self.current = chosen.target
        except Exception as exc:  # report it and stay alive for the next instruction
            state = State(instruction, reason=f"crash: {type(exc).__name__}: {exc}")
        timings["total"] = int((time.monotonic() - started) * 1000)
        if not attempts or attempts[-1] is not state:
            attempts.append(state)
        return Result(instruction, chosen, state, timings, attempts)

    def _perform(self, instruction: str, chosen: Route, lap, timings: dict,
                 attempts: list[State]) -> State:
        ui = self.ui(chosen.target)
        desktop = None if chosen.target == "browser" else self.desktop
        window_command = chosen.source == "window"
        text = instruction if window_command else self._strip_place(instruction, chosen.target)
        lap("switch")

        # Scrolls and page loads are verified against the screen from before them.
        before_hash = None
        if parse_scroll(text) is not None or (desktop is None and text.lower().startswith(
                ("open ", "go to ", "visit ", "browse to "))):
            if desktop is None or desktop.wait():
                before_hash = ui.locator.snapshot().hash
            lap("observe")

        state = command(text, ui, desktop, dry=self.dry)
        if state is not None:
            lap("execute")
            state = command_verifier_node(state, ui, self.desktop, before_hash)
            lap("verify")
            return state
        if desktop and not desktop.wait():
            lap("focus")
            return State(instruction, reason="the window to act on is not active")
        if desktop:
            lap("focus")
        _, state = run_step(text, ui, self.model, self.attempts, on_attempt=attempts.append)
        timings.update(state.trace.get("timings_ms", {}))
        return state


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("instructions", nargs="+")
    args = parser.parse_args()
    agent = Agent(load_model(desktop=True))
    try:
        for instruction in args.instructions:
            print(f"\n> {instruction}")
            done = agent.run(instruction)
            print(f"  {done.route.target} ({done.route.source})  "
                  f"{'PASS' if done.ok else 'FAIL'}: {done.state.reason}  {done.timings_ms}")
    finally:
        agent.close()


if __name__ == "__main__":
    main()

"""Verbose chat loop for testing the agent by hand, on web pages and Linux apps.

    .venv/bin/python -m ui.agent.chat
    .venv/bin/python -m ui.agent.chat --url en.wikipedia.org

Run from the project root with PYTHONPATH=src. Type an instruction, or /help. Laya
sends each one to the browser or the desktop. Clicks and typing are shown and
confirmed before they run (/confirm off to stop that); opening, scrolling and
window commands are not.
The session is logged to logs/chat-<time>.jsonl, which holds text read from the screen.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

from ui.agent.agent import Agent
from ui.agent.nodes import describe
from ui.agent.trace import report
from ui.agent.workflow import load_model
from ui.backend.main import UI
from ui.backend.types import ActionResult

HELP = """  <instruction>     e.g. open wikipedia.org, open Calculator, click the 7 button in Calculator
  open <app|site>   launch an installed app, or load a web page
  scroll down|up [a bit|twice], scroll to the top|bottom|<name>
  switch to <app>, next window, previous window, list windows
  tile [app] left|right|top|bottom [half|quarter|3/4], top left, maximize
  split screen, split <app> and <app> [and <app> and <app>]
  Say "in <app>" or "on Wikipedia" when the side is not obvious.
  /screen [browser|desktop] [word]   list what the agent sees; a word filters the lines
  /url <address>    open a page in the browser
  /confirm on|off   ask before each click or typing (starts on)
  /dry on|off       route and locate, but never act
  /attempts <n>     try up to n elements per instruction
  /retarget         act on the next desktop window you switch to
  /help, /quit"""


class Confirmed:
    """One UI's executor: shows each action on an element and asks before doing it."""

    def __init__(self, ui: UI, chat: "Chat") -> None:
        self.ui, self.chat, self.executor = ui, chat, ui.executor

    def __getattr__(self, name):  # open, scroll and press pass straight through
        return getattr(self.executor, name)

    def click(self, el):
        return self._act("click", el)

    def type(self, el, text, **kw):
        return self._act("type", el, text, **kw)

    def select(self, el, option):
        return self._act("select", el, option)

    def _act(self, action: str, el, *args, **kw) -> ActionResult:
        value = f' "{args[0]}"' if args else ""
        side = "desktop" if self.ui.target == "linux" else "browser"
        print(f"  about to {action}{value} on {describe(el)} ({side})")
        if self.chat.dry:
            return ActionResult(False, "dry-run", "skipped (dry run)")
        if self.chat.confirm:
            if input("  run it? [y/N] ").strip().lower() != "y":
                return ActionResult(False, "confirm", "declined")
            # Answering moved focus to the terminal; verify against the app.
            if self.ui.target == "linux" and not self.chat.agent.desktop.wait():
                return ActionResult(False, "confirm", "the target window is not active")
        return getattr(self.executor, action)(el, *args, **kw)


class Chat:
    def __init__(self, model, log, **agent_kw) -> None:
        self.log, self.confirm = log, True
        self.agent = Agent(model, guard=self.guard, **agent_kw)

    def guard(self, ui: UI) -> None:
        """Put confirmation in front of every UI the agent makes."""
        ui.executor = Confirmed(ui, self)

    @property
    def dry(self) -> bool:
        return self.agent.dry

    def command(self, line: str) -> bool:
        """Handle a /command. False means quit."""
        name, _, rest = line.partition(" ")
        rest = rest.strip()
        if name in ("/quit", "/exit"):
            return False
        if name == "/confirm" and rest in ("on", "off"):
            self.confirm = rest == "on"
            print(f"  confirm is {rest}")
        elif name == "/dry" and rest in ("on", "off"):
            self.agent.dry = rest == "on"
            print(f"  dry is {rest}")
        elif name == "/attempts" and rest.isdigit() and int(rest) > 0:
            self.agent.attempts = int(rest)
            print(f"  attempts: {rest}")
        elif name == "/url" and rest:
            result = self.agent.ui("browser").executor.open(rest)
            if result.ok:
                self.agent.current = "browser"
            print(f"  {'opened' if result.ok else result.error} in {result.ms} ms")
        elif name == "/retarget":
            self.agent.desktop.target = None
            print("  the next window you switch to becomes the desktop target")
        elif name == "/screen":
            self.screen(rest)
        else:
            print(HELP)
        return True

    def screen(self, rest: str) -> None:
        """What the agent sees on one side: the last one used, unless named."""
        side, _, word = rest.partition(" ")
        if side not in ("browser", "desktop"):
            side, word = self.agent.current or "desktop", rest
        ui = self.agent.ui(side)
        if side == "desktop" and not self.agent.desktop.wait():
            print("  the target window is not active")
            return
        snapshot = ui.locator.snapshot()
        lines = [f"{describe(e)}  actions={','.join(sorted(e.actions)) or '-'}"
                 for e in snapshot.elements]
        shown = [line for line in lines if word.strip().lower() in line.lower()]
        for line in shown:
            print(f"    {line[:120]}")
        print(f"  {side}: {len(shown)} of {len(lines)} elements"
              + (f" ({snapshot.reason})" if snapshot.reason else ""))

    def instruction(self, line: str) -> None:
        done = self.agent.run(line)
        how = done.route.source
        if done.route.confidence is not None:
            how += f", Laya: {done.route.choice} {done.route.confidence:.2f}"
        print(f"  ROUTE {done.route.target} ({how})")
        for number, state in enumerate(done.attempts, 1):
            if len(done.attempts) > 1:
                print(f"  --- attempt {number}")
            print(report(state) or f"  {'PASS' if state.ok else 'FAIL'}: {state.reason}")
        steps = ", ".join(f"{step} {ms / 1000:.1f}s" for step, ms in done.timings_ms.items())
        print(f"  took: {steps} (includes time waiting for you)")
        json.dump({"time": datetime.now().isoformat(timespec="seconds"), "instruction": line,
                   "target": done.route.target, "route_source": done.route.source,
                   "route_choice": done.route.choice, "route_confidence": done.route.confidence,
                   "timings_ms": done.timings_ms,
                   "attempts": [{"ok": s.ok, "reason": s.reason, **s.trace}
                                for s in done.attempts]},
                  self.log)
        self.log.write("\n")
        self.log.flush()

    def loop(self) -> None:
        print(HELP)
        while True:
            try:
                line = input(f"\n{self.agent.current or 'agent'}> ").strip()
                if line.startswith("/"):
                    if not self.command(line):
                        return
                elif line:
                    self.instruction(line)
            except EOFError:
                return
            except KeyboardInterrupt:
                print("\n  interrupted (/quit to leave)")
            except Exception as exc:  # keep the session alive for the next try
                print(f"  error: {type(exc).__name__}: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", help="web page to start on")
    parser.add_argument("--headless", action="store_true", help="hide the browser window")
    args = parser.parse_args()

    print("loading the model...")
    model = load_model(desktop=True)
    path = Path("logs") / f"chat-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    path.parent.mkdir(exist_ok=True)

    with tempfile.TemporaryDirectory() as profile, \
            open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as log:
        chat = Chat(model, log, profile_dir=profile, headless=args.headless)
        try:
            if args.url:
                chat.command(f"/url {args.url}")
            chat.loop()
        finally:
            chat.agent.close()
    print(f"log written to {path}")


if __name__ == "__main__":
    main()

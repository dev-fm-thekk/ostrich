"""Run instructions and log every step the agent takes: locate, execute, verify.

    .venv/bin/python -m ui.agent.trace --url en.wikipedia.org 'go to the talk page'
    .venv/bin/python -m ui.agent.trace --desktop 'open Text Editor' 'write "milk" in the note'
    .venv/bin/python -m ui.agent.trace --url example.com      # type instructions one by one

Run from the project root with PYTHONPATH=src. Every instruction is also written as
one JSON line to logs/trace-<time>.jsonl. The log holds text read from the screen,
so look through it before sharing it. Actions are real and are not confirmed first.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

from ui.agent.commands import command
from ui.agent.nodes import State
from ui.agent.workflow import Desktop, load_model, run_step
from ui.backend.main import UI


def _ranked(probabilities: dict[str, float]) -> list[tuple[str, float]]:
    return sorted(probabilities.items(), key=lambda item: -item[1])


def report(state: State) -> str:
    """The trace of one attempt, as readable text."""
    lines = []
    if found := state.trace.get("locator"):
        lines += ["  LOCATE",
                  f"    intent: {found['intent'] or 'not stated'}",
                  f"    elements: {found['elements']} on screen, {found['enabled']} usable, "
                  f"{found['fit_intent']} fit the intent, {len(found['shortlist'])} offered"]
        if found["snapshot_note"]:
            lines.append(f"    note: {found['snapshot_note']}")
        chances = found.get("probabilities", {})
        for item in found["shortlist"]:
            chance = f"  p={chances[item['element']]:.2f}" if item["element"] in chances else ""
            mark = "->" if item["element"] == found.get("chosen") else "  "
            lines.append(f"    {mark} score={item['score']:<5}{chance}  {item['element']}")
        if "chosen" not in found:
            lines.append(f"    result: {state.reason}")
    if done := state.trace.get("executor"):
        lines += ["  EXECUTE",
                  f"    element: {done['element']}",
                  f"    possible actions: {', '.join(done['possible']) or 'none for this intent'}"]
        for name, chance in _ranked(done.get("probabilities", {})):
            lines.append(f"       p={chance:.2f}  {name}")
        if "action" in done:
            text = f' "{done["text"]}"' if done["text"] and done["action"] != "click" else ""
            lines.append(f"    action: {done['action']}{text}  (p={done['confidence']:.2f})")
        lines.append(f"    result: {'ok' if done['ok'] else done['error']} "
                     f"via {done['method']} in {done['ms']} ms")
    if checked := state.trace.get("verifier"):
        lines.append("  VERIFY")
        if "expected" in checked:  # scroll and window commands have no expectation
            lines.append(f"    expected: {checked['expected']}")
            lines.append(f"    new on screen: {checked['appeared_total']}")
            lines += [f"       {line[:100]}" for line in checked["appeared"]]
            lines.append(f"    Laya thinks done: {checked['laya_done']:.2f} (not used for pass or fail)")
        lines.append(f"    {'PASS' if checked['ok'] else 'FAIL'}: {checked['reason']}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("instructions", nargs="*", help="if none, you are asked for them")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--url", help="web page to start on")
    target.add_argument("--desktop", action="store_true", help="act on Linux apps")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--attempts", type=int, default=1)
    parser.add_argument("--log", type=Path, help="log file (default: logs/trace-<time>.jsonl)")
    args = parser.parse_args()

    print("loading the model...")
    model = load_model(args.desktop)
    path = args.log or Path("logs") / f"trace-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)

    def typed():
        while True:
            try:
                line = input("\ninstruction (empty to quit)> ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if not line:
                return
            yield line

    with tempfile.TemporaryDirectory() as profile, \
            open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as log:
        ui = (UI("linux") if args.desktop
              else UI("browser", profile_dir=profile, headless=args.headless))
        try:
            desktop = Desktop(ui) if args.desktop else None
            if args.url:
                opened = ui.executor.open(args.url)
                if not opened.ok:
                    raise SystemExit(f"could not open {args.url}: {opened.error}")

            for instruction in args.instructions or typed():
                print(f"\n=== {instruction}")
                started = time.monotonic()
                attempts: list[State] = []
                opened = command(instruction, ui, desktop)
                if opened:
                    attempts.append(opened)
                elif desktop and not desktop.wait():
                    print("  stopped: the window to act on is not active")
                    break
                else:
                    try:
                        run_step(instruction, ui, model, args.attempts, on_attempt=attempts.append)
                    except Exception as exc:  # log it and take the next instruction
                        attempts.append(State(instruction, reason=f"crash: {type(exc).__name__}: {exc}"))
                for state in attempts:
                    print(report(state) or f"  {'PASS' if state.ok else 'FAIL'}: {state.reason}")
                seconds = round(time.monotonic() - started, 1)
                print(f"  took {seconds}s")
                json.dump({"time": datetime.now().isoformat(timespec="seconds"),
                           "instruction": instruction, "seconds": seconds,
                           "attempts": [{"ok": s.ok, "reason": s.reason, **s.trace}
                                        for s in attempts]}, log)
                log.write("\n")
                log.flush()
        finally:
            ui.close()
    print(f"\nlog written to {path}")


if __name__ == "__main__":
    main()

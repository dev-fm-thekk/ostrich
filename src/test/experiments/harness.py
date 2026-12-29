"""Shared parts of the experiments: model loading, safety guard, trials and result.md."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # src/

from ui.agent.nodes import describe  # noqa: E402
from ui.agent.workflow import load_model, run_step  # noqa: E402, F401
from ui.backend.types import ActionResult  # noqa: E402

RESULTS = Path(__file__).resolve().with_name("result.md")


class Guard:
    """Wraps an executor: an action runs only if `allowed(action, element)` says so."""

    def __init__(self, executor, allowed: Callable) -> None:
        self.executor, self.allowed = executor, allowed

    def __getattr__(self, name):
        if name not in ("click", "type", "select"):
            return getattr(self.executor, name)

        def guarded(el, *args, **kw):
            if not self.allowed(name, el):
                return ActionResult(False, "guard", "blocked")
            return getattr(self.executor, name)(el, *args, **kw)

        return guarded


@dataclass
class Trial:
    instruction: str
    expected: str  # what should be true afterwards, in words
    check: Callable[[], bool]  # looks at the app itself, not at the agent's verifier


def _holds(check: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            if check():
                return True
        except Exception:
            pass  # e.g. the page is still loading
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.3)


def row(number, instruction, expected, chosen, confidence, action, verifier, actual, seconds) -> dict:
    return dict(locals())


def run_trial(number: int, trial: Trial, ui, model) -> dict:
    print(f"\n> {trial.instruction}")
    started = time.monotonic()
    try:
        _, state = run_step(trial.instruction, ui, model)
    except Exception as exc:  # one crash must not lose the other results
        return row(number, trial.instruction, trial.expected, "-", "-", "-",
                   f"crash: {type(exc).__name__}", "FAIL", time.monotonic() - started)
    seconds = time.monotonic() - started
    blocked = state.result is not None and state.result.error == "blocked"
    actual = "BLOCKED" if blocked else "PASS" if _holds(trial.check) else "FAIL"
    print(f"  actual  -> {actual}")
    element = state.element
    return row(number, trial.instruction, trial.expected,
               describe(element) if element else "nothing",
               f"{state.element_confidence:.2f}" if element else "-",
               state.action or "-", "PASS" if state.ok else f"FAIL ({state.reason})",
               actual, seconds)


def write_results(name: str, title: str, setup: list[str], rows: list[dict]) -> None:
    """Replace this experiment's section of result.md, keeping everything else."""
    def cell(value) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ")[:70]

    passed = sum(r["actual"] == "PASS" for r in rows)
    agreed = sum((r["verifier"] == "PASS") == (r["actual"] == "PASS") for r in rows)
    lines = [f"## {title}", "", f"Run: {datetime.now():%Y-%m-%d %H:%M}", ""]
    lines += [f"- {item}" for item in setup]
    lines += ["", "| # | Instruction | Expected | Element chosen | Confidence | Action "
              "| Agent's verifier | Actual | Time (s) |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        values = [r[k] for k in ("number", "instruction", "expected", "chosen",
                                 "confidence", "action", "verifier", "actual")]
        lines.append("| " + " | ".join(map(cell, values)) + f" | {r['seconds']:.1f} |")
    lines += ["", f"**Actual passes: {passed}/{len(rows)}. "
              f"Agent's verifier agreed with the actual result: {agreed}/{len(rows)}.**"]
    begin, end = f"<!-- begin {name} -->", f"<!-- end {name} -->"
    section = "\n".join([begin, *lines, end])
    text = RESULTS.read_text() if RESULTS.exists() else "# Agent experiments\n"
    if begin in text and end in text:
        text = text[:text.index(begin)] + section + text[text.index(end) + len(end):]
    else:
        text = text.rstrip() + "\n\n" + section + "\n"
    RESULTS.write_text(text)
    print(f"\n{passed}/{len(rows)} passed. Written to {RESULTS}")

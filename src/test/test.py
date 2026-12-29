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

"""The three nodes of a micro step: locate, execute, verify. Laya makes the decisions.

Laya does not generate text. It only picks among options we give it, so each node
turns its question into a list of choices.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from ..backend.locator.common import build_fingerprint
from ..backend.main import UI
from ..backend.types import ActionResult, Element, Expectation, Query
from ..backend.windows import WindowError

# Laya gives the options of one question only 192 tokens, so offer few elements.
MAX_OPTIONS = 10

ACTIONS = {
    "click": "press a button or a link, or tick a checkbox",
    "type": "write or enter text into a field",
    "select": "choose a value from a drop-down list",
}

_QUOTED = re.compile(r'"([^"]*)"')
_TYPE_VERBS = re.compile(r"^\W*(?:please\s+)?(?:type|write|enter|insert|fill|put|input|search)\b", re.IGNORECASE)
_SELECT_VERBS = re.compile(r"^\W*(?:please\s+)?(?:choose|select|pick|set)\b", re.IGNORECASE)

# Words that say nothing about which element is meant.
_FILLER = frozenset("""a an the to of in on at for from with by as and or is are be this that these those
it its i me my we our you your please click press tap type write enter insert""".split())


def intent_of(instruction: str) -> str | None:
    """"type", "select" or "click", as the wording asks. None if it does not say."""
    if _QUOTED.search(instruction):
        if _TYPE_VERBS.search(instruction):
            return "type"
        if _SELECT_VERBS.search(instruction):
            return "select"
        if not re.search(r"^\W*(?:click|press|tap|open)\b", instruction, re.IGNORECASE):
            return None
    return "click"


def _supports(el: Element, intent: str | None) -> bool:
    if intent is None:
        return bool(el.actions)
    if intent == "click":
        return bool(el.actions & {"click", "toggle"})
    return intent in el.actions


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower())) - _FILLER


@dataclass
class State:
    """Everything one instruction accumulates on its way through the nodes."""

    instruction: str
    tried: set = field(default_factory=set)  # fingerprints that already failed
    element: Element | None = None
    element_confidence: float = 0.0
    action: str | None = None
    action_confidence: float = 0.0
    result: ActionResult | None = None
    before: tuple[str, list[str]] | None = None  # snapshot hash, element lines
    ok: bool = False
    reason: str = ""
    laya_verdict: float | None = None  # Laya's P(instruction carried out)
    trace: dict = field(default_factory=dict)  # what each node saw and decided, for logging

    @property
    def text(self) -> str | None:
        """The value to type or select: the quoted part of the instruction."""
        found = _QUOTED.search(self.instruction)
        return found.group(1) if found else None


def describe(el: Element) -> str:
    parts = [str(el.role), f'"{el.name_norm}"' if el.name_norm else "(no name)"]
    if el.value:
        parts.append(f'containing "{el.value[:30]}"')
    if "checked" in el.states:
        parts.append("(checked)")
    return " ".join(parts)


def _evidence(lines_before: list[str], elements) -> list[str]:
    """Lines that are new since the action.

    Desktop apps change on their own (signal strength, clocks), and highlighting
    a row is not opening it, so icons, numbers and selection do not count.
    """
    def plain(line: str) -> str:
        return re.sub(r"\d+", "#", line.replace("'selected', ", "").replace(", 'selected'", "")
                      .replace("'selected'", ""))

    seen = {plain(line) for line in lines_before}
    return [line for line in _lines(e for e in elements if e.role != "image")
            if plain(line) not in seen]


def _lines(elements) -> list[str]:
    # Focus is left out: moving the cursor is not a result of an instruction.
    # The whole value: text added past what describe() shows is still a change.
    return [f"{describe(e)} {e.value!r} {sorted(e.states - {'focused'})}" for e in elements]


def _choose(model: Any, state: dict, question: str,
            options: dict[str, str]) -> tuple[str, float, dict[str, float]]:
    """Ask Laya one multiple-choice question.

    Returns (option key, its probability, probability of every option by its text).
    """
    answer = model.predict(state, {"q": {"type": "choice", "instructions": question,
                                         "criteria": options}})["answers"]["q"]
    choice = answer["choice"]
    every = {options[key]: float(p) for key, p in answer["probabilities"].items()}
    return choice, float(answer["probabilities"][choice]), every


def _scores(instruction: str, elements: list[Element]) -> list[float]:
    """How well each element's name and role match the words of the instruction.

    A word found on few elements counts for more than one found on many.
    """
    # In a type or select instruction the quoted part is the value, not the element.
    if intent_of(instruction) in ("type", "select"):
        instruction = _QUOTED.sub(" ", instruction)
    wanted = _words(instruction)
    words = [_words(f"{el.name_norm} {el.role}") for el in elements]
    weight = {w: math.log(1 + len(elements) / (1 + sum(w in found for found in words))) for w in wanted}
    return [sum(weight[w] for w in wanted & found) for found in words]


def _shortlist(instruction: str, elements: list[Element]) -> list[Element]:
    """Cut a long page down to the best matching elements, kept in page order."""
    if len(elements) <= MAX_OPTIONS:
        return elements
    scores = _scores(instruction, elements)
    # Ties: the shorter name has less in it that was not asked for.
    best = sorted(range(len(elements)),
                  key=lambda i: (-scores[i], len(_words(elements[i].name_norm)), i))[:MAX_OPTIONS]
    return [elements[i] for i in sorted(best)]


def _appends(ui: UI, el: Element) -> bool:
    """On the desktop, typing adds to existing text so a document is never wiped."""
    return ui.target == "linux" and bool(el.value)


def locator_node(state: State, ui: UI, model: Any) -> State:
    """Snapshot the screen and let Laya decide which element to act on."""
    snapshot = ui.locator.snapshot()
    state.before = (snapshot.hash, _lines(snapshot.elements))
    state.element = None
    intent = intent_of(state.instruction)
    enabled = [e for e in snapshot.elements
               if e.actions and "enabled" in e.states
               and build_fingerprint(e) not in state.tried]
    fitting = [e for e in enabled if _supports(e, intent)]
    usable = _shortlist(state.instruction, fitting)
    log = state.trace["locator"] = {
        "intent": intent, "elements": len(snapshot.elements), "enabled": len(enabled),
        "fit_intent": len(fitting), "snapshot_note": snapshot.reason,
        "shortlist": [{"element": describe(el), "score": round(score, 2)}
                      for el, score in zip(usable, _scores(state.instruction, usable))],
    }
    if not usable:
        state.reason = {"type": "nothing on screen can be typed into",
                        "select": "nothing on screen has choices to select"}.get(
                            intent, "nothing on screen can be acted on")
        return state

    options = {f"e{i}": describe(el) for i, el in enumerate(usable, 1)}
    if len(usable) == 1:
        key, probability = "e1", 1.0
    else:
        key, probability, log["probabilities"] = _choose(
            model, {"instruction": state.instruction},
            "Which element must be used to carry out the instruction?", options)
    state.element = usable[int(key[1:]) - 1]
    state.element_confidence = probability
    log["chosen"], log["confidence"] = describe(state.element), probability
    return state


def executor_node(state: State, ui: UI, model: Any) -> State:
    """Let Laya decide how to act on the element, then do it."""
    el = state.element
    possible = {name: text for name, text in ACTIONS.items() if name in el.actions}
    if "toggle" in el.actions:
        possible["click"] = ACTIONS["click"]
    if state.text is None:  # there is nothing to type or select
        possible.pop("type", None)
        possible.pop("select", None)
    intent = intent_of(state.instruction)
    if intent is not None:  # never do something other than what was asked
        possible = {name: text for name, text in possible.items() if name == intent}
    log = state.trace["executor"] = {"intent": intent, "element": describe(el),
                                     "possible": sorted(possible)}
    if not possible:
        state.result = ActionResult(False, "none", "unsupported")
        log.update(ok=False, method="none", error="unsupported", ms=0)
        return state

    if len(possible) == 1:
        state.action, state.action_confidence = next(iter(possible)), 1.0
    else:
        state.action, state.action_confidence, log["probabilities"] = _choose(
            model, {"instruction": state.instruction, "element": describe(el)},
            "How should the element be used to carry out the instruction?", possible)

    if state.action == "type":
        state.result = ui.executor.type(el, state.text, clear=not _appends(ui, el))
    elif state.action == "select":
        state.result = ui.executor.select(el, state.text)
    else:
        state.result = ui.executor.click(el)
    log.update(action=state.action, confidence=state.action_confidence, text=state.text,
               ok=state.result.ok, method=state.result.method, error=state.result.error,
               ms=state.result.ms)
    return state


def verifier_node(state: State, ui: UI, model: Any) -> State:
    """Check the screen for the expected change, and record Laya's own opinion."""
    if not state.result.ok:
        state.ok, state.reason = False, f"action failed: {state.result.error}"
        state.trace["verifier"] = {"ran": False, "ok": False, "reason": state.reason}
        return state

    el, (before_hash, before) = state.element, state.before
    query = Query(role=str(el.role), label=el.name_norm) if el.name_norm else None
    if state.action in ("type", "select") and query:
        value = state.text
        if state.action == "type" and _appends(ui, el):
            value = el.value + state.text
        expected = Expectation(query=query, value=value)
    elif el.role in ("checkbox", "radio") and query:
        wanted = "!checked" if el.role == "checkbox" and "checked" in el.states else "checked"
        expected = Expectation(query=query, state=wanted)
    else:
        expected = Expectation(snapshot_changed=True, previous_hash=before_hash)
    checked = ui.verifier.verify(expected)

    after = ui.locator.snapshot().elements
    if ui.target == "linux":
        appeared = _evidence(before, after)
    else:
        appeared = [line for line in _lines(after) if line not in before]
    state.ok, state.reason = checked.ok, checked.reason or ""
    if state.ok and not appeared:
        state.ok, state.reason = False, "nothing visible changed"

    answer = model.predict(
        {"instruction": state.instruction, "action": f"{state.action} {describe(el)}",
         "new_on_screen": appeared[:5]},
        {"done": {"type": "noul", "instructions": "Was the instruction carried out?"}},
    )["answers"]["done"]
    state.laya_verdict = float(answer["noul"])
    state.trace["verifier"] = {
        "ran": True,
        "expected": {k: v for k, v in (("label", query and expected.query and query.label),
                                       ("state", expected.state), ("value", expected.value),
                                       ("screen_changed", expected.snapshot_changed or None)) if v},
        "ok": state.ok, "reason": state.reason, "appeared": appeared[:10],
        "appeared_total": len(appeared), "ms": checked.ms, "laya_done": state.laya_verdict,
    }
    return state


# How far a window may be from where it was put (terminals snap to whole cells).
_TOLERANCE_PX = 40


def _check_windows(desktop: Any, done: dict) -> tuple[bool, str]:
    """Ask GNOME again which window has focus and where the placed ones are."""
    windows = {w.id: w for w in desktop.windows.list()}
    focus = done.get("focus")
    if focus is not None and not (focus in windows and windows[focus].focus):
        return False, "the window asked for does not have focus"
    for window_id, wanted in done.get("rects", []):
        got = desktop.windows.rect(windows[window_id]) if window_id in windows else None
        if got is None or any(abs(a - b) > _TOLERANCE_PX for a, b in zip(wanted, got)):
            return False, f"a window is not where it was put: wanted {tuple(wanted)}, got {got}"
    return True, "window focus and position confirmed"


def command_verifier_node(state: State, ui: UI, desktop: Any, before_hash: str | None) -> State:
    """The verifier for instructions that skip locate and execute.

    `before_hash` is the screen before a scroll or page load.
    """
    done = state.trace.get("command", {"kind": "open_app"})  # Desktop.open leaves none
    kind = done["kind"]
    if not state.ok:
        state.trace["verifier"] = {"ran": False, "ok": False, "reason": state.reason}
        return state
    started = time.monotonic()
    if kind in ("scroll", "open_url"):
        checked = ui.verifier.verify(Expectation(snapshot_changed=True, previous_hash=before_hash))
        ok, reason = checked.ok, checked.reason or ""
    elif kind == "open_app":
        ok = desktop.target is not None and ui.locator.active_pid() == desktop.target
        reason = "the app's window is active" if ok else "the app's window is not active"
    else:
        try:
            ok, reason = _check_windows(desktop, done)
        except WindowError as exc:
            ok, reason = False, str(exc)
    state.ok, state.reason = ok, f"{state.reason}; {reason}"
    state.trace["verifier"] = {"ran": True, "ok": ok, "reason": reason,
                               "ms": int((time.monotonic() - started) * 1000)}
    return state

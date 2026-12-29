"""Decide whether an instruction is for the web browser or for a desktop app."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from ui.agent.commands import parse_scroll

Target = Literal["browser", "desktop"]

QUESTION = "Where must `request` be carried out?"
OPTIONS = {
    "browser": "a website or web page opened in the web browser, such as Wikipedia: "
               "links, articles, web search",
    "desktop": "an application installed on this computer, such as Settings, Calculator "
               "or Text Editor",
}
# "scroll down on Wikipedia" and "scroll down in Settings" say where; "scroll down" does not.
_PLACE = re.compile(r"\b(?:in|on)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Route:
    target: Target
    source: str  # "laya", "current" (no place named) or "window" (only the desktop can)
    choice: Target | None = None  # what Laya said
    confidence: float | None = None


def route(instruction: str, model: Any, current: Target | None = None) -> Route:
    """Ask Laya to pick one of the two. `current` is where the last instruction went.

    A scroll that names no place stays there without asking. Laya's confidence cannot
    tell these apart: it was 0.52 on a correct answer and 0.58 on a bare "scroll down".
    """
    if current is not None and parse_scroll(instruction) and not _PLACE.search(instruction):
        return Route(current, "current")
    answer = model.predict(
        {"request": instruction},
        {"route": {"type": "choice", "instructions": QUESTION, "criteria": OPTIONS}},
    )["answers"]["route"]
    choice = answer["choice"]
    confidence = float(answer["probabilities"][choice])
    return Route(choice, "laya", choice, confidence)

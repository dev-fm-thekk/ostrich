"""Checks and result handling shared by both executor adapters."""

from __future__ import annotations

import time
from typing import Any, Callable

from ..types import ActionResult, Element


class ActionError(Exception):
    """Raised inside an adapter; `run` turns it into an ActionResult."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def run(method: str, action: Callable[[], str | None], classify: Callable[[Exception], str]) -> ActionResult:
    """Run `action`, never raising. It may return a more precise method name."""
    start = time.monotonic()
    error = None
    try:
        method = action() or method
    except ActionError as exc:
        error = exc.code
    except Exception as exc:  # expected UI failures must come back as values
        error = classify(exc)
    return ActionResult(error is None, method, error, int((time.monotonic() - start) * 1000))


def require(locator: Any, el: Element, action: str | None = None) -> Any:
    """Return the native handle for `el`, or fail with stale/not_actionable/unsupported."""
    handle = locator.resolve(el.id) if locator is not None else None
    if handle is None:
        raise ActionError("stale")
    if action is not None:
        if "enabled" not in el.states:
            raise ActionError("not_actionable")
        if action not in el.actions:
            raise ActionError("unsupported")
    return handle

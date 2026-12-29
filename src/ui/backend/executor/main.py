"""Executor protocol and lazy adapter factory."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from ..types import ActionResult, Element


@runtime_checkable
class Executor(Protocol):
    """Port for performing UI actions against a normalized Element."""

    def open(self, target: str) -> ActionResult: ...

    def click(self, el: Element, button: str = "left", count: int = 1) -> ActionResult: ...

    def type(
        self, el: Element, text: str, clear: bool = True, submit: bool = False
    ) -> ActionResult: ...

    def press(self, keys: str) -> ActionResult: ...

    def scroll(
        self, el: Element | None = None, direction: str = "down", amount: float = 1
    ) -> ActionResult: ...

    def select(self, el: Element, option: str) -> ActionResult: ...


def create(target: str, **kw: Any) -> Executor:
    """Lazily import and construct the Executor adapter for the given target."""
    if target == "linux":
        from .linux import LinuxExecutor

        return LinuxExecutor(**kw)
    if target == "browser":
        from .browser import BrowserExecutor

        return BrowserExecutor(**kw)
    raise ValueError(f"Unsupported target: {target!r}")

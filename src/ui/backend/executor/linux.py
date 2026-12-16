"""Linux AT-SPI / Portal executor adapter (implementation in OST-105)."""

from __future__ import annotations

from typing import Any

from ..types import ActionResult, Element


class LinuxExecutor:
    """Executor adapter targeting Linux desktop apps via AT-SPI and xdg-desktop-portal."""

    def __init__(self, **kw: Any) -> None:
        self._options = kw

    def open(self, target: str) -> ActionResult:
        raise NotImplementedError("LinuxExecutor.open is not implemented yet")

    def click(self, el: Element, button: str = "left", count: int = 1) -> ActionResult:
        raise NotImplementedError("LinuxExecutor.click is not implemented yet")

    def type(
        self, el: Element, text: str, clear: bool = True, submit: bool = False
    ) -> ActionResult:
        raise NotImplementedError("LinuxExecutor.type is not implemented yet")

    def press(self, keys: str) -> ActionResult:
        raise NotImplementedError("LinuxExecutor.press is not implemented yet")

    def scroll(
        self, el: Element | None = None, direction: str = "down", amount: int = 1
    ) -> ActionResult:
        raise NotImplementedError("LinuxExecutor.scroll is not implemented yet")

    def select(self, el: Element, option: str) -> ActionResult:
        raise NotImplementedError("LinuxExecutor.select is not implemented yet")

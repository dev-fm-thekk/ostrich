"""Browser Playwright executor adapter (implementation in OST-106)."""

from __future__ import annotations

from typing import Any

from ..types import ActionResult, Element


class BrowserExecutor:
    """Executor adapter targeting web pages via Playwright."""

    def __init__(self, **kw: Any) -> None:
        self._options = kw

    def open(self, target: str) -> ActionResult:
        raise NotImplementedError("BrowserExecutor.open is not implemented yet")

    def click(self, el: Element, button: str = "left", count: int = 1) -> ActionResult:
        raise NotImplementedError("BrowserExecutor.click is not implemented yet")

    def type(
        self, el: Element, text: str, clear: bool = True, submit: bool = False
    ) -> ActionResult:
        raise NotImplementedError("BrowserExecutor.type is not implemented yet")

    def press(self, keys: str) -> ActionResult:
        raise NotImplementedError("BrowserExecutor.press is not implemented yet")

    def scroll(
        self, el: Element | None = None, direction: str = "down", amount: int = 1
    ) -> ActionResult:
        raise NotImplementedError("BrowserExecutor.scroll is not implemented yet")

    def select(self, el: Element, option: str) -> ActionResult:
        raise NotImplementedError("BrowserExecutor.select is not implemented yet")

"""Browser Playwright executor adapter."""

from __future__ import annotations

from typing import Any

from ..types import ActionResult, Element
from .common import ActionError, require, run

TIMEOUT_MS = 5000
SCROLL_STEP_PX = 300
_KEY_NAMES = {
    "ctrl": "Control", "control": "Control", "alt": "Alt", "shift": "Shift",
    "super": "Meta", "meta": "Meta", "enter": "Enter", "return": "Enter",
    "esc": "Escape", "escape": "Escape", "tab": "Tab", "space": "Space",
    "backspace": "Backspace", "delete": "Delete", "home": "Home", "end": "End",
    "pageup": "PageUp", "pagedown": "PageDown", "left": "ArrowLeft",
    "right": "ArrowRight", "up": "ArrowUp", "down": "ArrowDown",
}


def _classify(exc: Exception) -> str:
    text = str(exc).lower()
    if "not attached" in text or "detached" in text or "context was destroyed" in text:
        return "stale"
    if "unknown key" in text:
        return "unsupported"
    if type(exc).__name__ == "TimeoutError":
        return "timeout"
    return "not_actionable"


class BrowserExecutor:
    """Executor adapter targeting web pages. Needs the BrowserLocator that owns the page."""

    def __init__(self, locator: Any | None = None, **kw: Any) -> None:
        self.locator = locator
        self._options = kw

    def _handle(self, el: Element, action: str | None = None) -> Any:
        handle = require(self.locator, el, action)
        if not handle.evaluate("e => e.isConnected"):
            raise ActionError("stale")
        return handle

    def _page(self) -> Any:
        if self.locator is None:
            raise ActionError("unsupported")
        return self.locator.page

    def open(self, target: str) -> ActionResult:
        def action() -> None:
            url = target if "://" in target or target.startswith("about:") else f"https://{target}"
            # Only web pages: a spoken or model-chosen target must not read local files.
            if url.split(":", 1)[0].lower() not in ("http", "https", "about"):
                raise ActionError("unsupported")
            self._page().goto(url, wait_until="domcontentloaded")

        return run("pw.goto", action, _classify)

    def click(self, el: Element, button: str = "left", count: int = 1) -> ActionResult:
        def action() -> None:
            self._handle(el, "click").click(button=button, click_count=count, timeout=TIMEOUT_MS)

        # A click that times out was blocked (covered or hidden), not slow.
        return run("pw.click", action, lambda e: "not_actionable" if _classify(e) == "timeout" else _classify(e))

    def type(self, el: Element, text: str, clear: bool = True, submit: bool = False) -> ActionResult:
        def action() -> None:
            handle = self._handle(el, "type")
            if clear:
                handle.fill(text, timeout=TIMEOUT_MS)
            else:
                handle.focus()
                self._page().keyboard.press("Control+End")
                self._page().keyboard.type(text)
            if submit:
                handle.press("Enter", timeout=TIMEOUT_MS)

        return run("pw.fill" if clear else "pw.type", action, _classify)

    def press(self, keys: str) -> ActionResult:
        def action() -> None:
            combo = "+".join(_KEY_NAMES.get(k.lower(), k) for k in keys.split("+"))
            page = self._page()
            # Synthetic keys do not reach the browser's own history shortcuts.
            if combo == "Alt+ArrowLeft":
                page.go_back()
            elif combo == "Alt+ArrowRight":
                page.go_forward()
            else:
                page.keyboard.press(combo)

        return run("pw.press", action, _classify)

    def scroll(self, el: Element | None = None, direction: str = "down", amount: int = 1) -> ActionResult:
        def action() -> None:
            if direction not in ("up", "down", "into_view"):
                raise ActionError("unsupported")
            handle = self._handle(el) if el is not None else None
            if direction == "into_view":
                if handle is None:
                    raise ActionError("unsupported")
                handle.scroll_into_view_if_needed(timeout=TIMEOUT_MS)
                return
            if handle is not None:
                handle.hover(timeout=TIMEOUT_MS)
            step = SCROLL_STEP_PX * amount
            self._page().mouse.wheel(0, step if direction == "down" else -step)

        return run("pw.scroll", action, _classify)

    def select(self, el: Element, option: str) -> ActionResult:
        def action() -> None:
            handle = self._handle(el, "select")
            labels = handle.evaluate("e => [...e.options].map(o => o.label)")
            if option not in labels:
                raise ActionError("unsupported")
            handle.select_option(label=option, timeout=TIMEOUT_MS)

        return run("pw.select_option", action, _classify)

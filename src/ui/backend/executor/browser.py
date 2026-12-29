"""Browser Playwright executor adapter."""

from __future__ import annotations

from typing import Any

from ..types import ActionResult, Element
from .common import ActionError, require, run

TIMEOUT_MS = 5000
SETTLE_MS = 200
_KEY_NAMES = {
    "ctrl": "Control", "control": "Control", "alt": "Alt", "shift": "Shift",
    "super": "Meta", "meta": "Meta", "enter": "Enter", "return": "Enter",
    "esc": "Escape", "escape": "Escape", "tab": "Tab", "space": "Space",
    "backspace": "Backspace", "delete": "Delete", "home": "Home", "end": "End",
    "pageup": "PageUp", "pagedown": "PageDown", "left": "ArrowLeft",
    "right": "ArrowRight", "up": "ArrowUp", "down": "ArrowDown",
}


# Native DOM events: no pointer is moved. SVG elements have no click() method.
_CLICK_JS = """(e, [button, count]) => {
  const fire = type => e.dispatchEvent(new MouseEvent(type,
    {bubbles: true, cancelable: true, composed: true, button: button === 'right' ? 2 : 0}));
  if (button === 'right') return void fire('contextmenu');
  e.focus?.();
  for (let i = 0; i < count; i++) e.click ? e.click() : fire('click');
  if (count === 2) fire('dblclick');
}"""

# Scroll the box around `start`, else the page, else the biggest scrolling panel
# (web apps often keep the page still and scroll a panel). False if nothing moved.
_SCROLL_JS = """(start, [direction, amount]) => {
  const root = document.scrollingElement || document.documentElement;
  const scrolls = e => {
    if (e.scrollHeight <= e.clientHeight + 1 || !e.clientHeight) return false;
    const overflow = getComputedStyle(e).overflowY;
    if (e === root) return overflow !== 'hidden' && getComputedStyle(document.body).overflowY !== 'hidden';
    return /auto|scroll|overlay/.test(overflow);
  };
  let box = start;
  while (box && !scrolls(box)) box = box.parentElement || box.getRootNode().host;
  const area = e => e.clientWidth * e.clientHeight;
  box = box || (scrolls(root) ? root : [...document.querySelectorAll('*')]
    .filter(scrolls).sort((a, b) => area(b) - area(a))[0]);
  if (!box) return false;
  const before = box.scrollTop;
  const view = box === root ? innerHeight : box.clientHeight;
  const step = view * 0.8 * amount;
  const top = {top: 0, bottom: box.scrollHeight, up: before - step, down: before + step}[direction];
  box.scrollTo({top, behavior: 'instant'});
  return box.scrollTop !== before;
}"""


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
        """Click through the DOM; no pointer is involved."""
        def action() -> None:
            handle = self._handle(el, "click")
            if button not in ("left", "right"):
                raise ActionError("unsupported")
            if not handle.is_visible():
                raise ActionError("not_actionable")
            handle.scroll_into_view_if_needed(timeout=TIMEOUT_MS)
            handle.evaluate(_CLICK_JS, [button, count])
            # A DOM click returns at once: let a navigation or new tab it started arrive.
            self._page().wait_for_timeout(SETTLE_MS)
            self._page().wait_for_load_state("domcontentloaded", timeout=TIMEOUT_MS)

        return run("dom.click", action, _classify)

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

    def scroll(self, el: Element | None = None, direction: str = "down", amount: float = 1) -> ActionResult:
        def action() -> None:
            if direction not in ("up", "down", "top", "bottom", "into_view"):
                raise ActionError("unsupported")
            handle = self._handle(el) if el is not None else None
            if direction == "into_view":
                if handle is None:
                    raise ActionError("unsupported")
                handle.scroll_into_view_if_needed(timeout=TIMEOUT_MS)
                return
            args = [direction, amount]
            if handle is not None:
                moved = handle.evaluate(_SCROLL_JS, args)
            else:
                moved = self._page().evaluate(f"args => ({_SCROLL_JS})(null, args)", args)
            if not moved:
                raise ActionError("not_actionable")  # already at the end, or nothing scrolls

        return run("dom.scroll", action, _classify)

    def select(self, el: Element, option: str) -> ActionResult:
        def action() -> None:
            handle = self._handle(el, "select")
            labels = handle.evaluate("e => [...e.options].map(o => o.label)")
            if option not in labels:
                raise ActionError("unsupported")
            handle.select_option(label=option, timeout=TIMEOUT_MS)

        return run("pw.select_option", action, _classify)

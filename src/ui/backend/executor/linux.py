"""Linux executor adapter: native AT-SPI calls; the portal for keys, and
for the pointer only when an element offers no native way to be pressed."""

from __future__ import annotations

import time
from typing import Any

from ..types import ActionResult, Element
from .common import ActionError, require, run
from .portal import Portal

# AT-SPI action names that stand for each of our actions.
SCROLL_PAGE = 0.8  # share of the visible height one scroll step moves
FOCUS_BACK_S = 5  # for the window to return after GNOME's permission window
_ACTION_NAMES = {
    "click": ("click", "press", "activate", "jump"),
    "toggle": ("toggle", "click", "activate"),
}


def _classify(exc: Exception) -> str:
    if isinstance(exc, PermissionError):
        return f"permission_denied: {exc}"
    if isinstance(exc, (ImportError, ValueError)):
        return "unsupported"
    text = str(exc).lower()
    if "defunct" in text or "no longer exists" in text or "unknownobject" in text:
        return "stale"
    if "timeout" in text or "timed out" in text:
        return "timeout"
    return "not_actionable"


def _grab_focus(node: Any) -> bool:
    try:
        return bool(node.get_component_iface().grab_focus())
    except Exception:
        return False


def _launch_app(target: str) -> bool:
    """Launch an installed app by desktop id or by its exact display name."""
    from gi.repository import Gio

    wanted = target.strip().lower().removesuffix(".desktop")
    for app in Gio.AppInfo.get_all():
        app_id = (app.get_id() or "").lower().removesuffix(".desktop")
        names = {app_id, app_id.rsplit(".", 1)[-1], (app.get_display_name() or "").lower()}
        if wanted in names:
            return bool(app.launch([], None))
    return False


class LinuxExecutor:
    """Executor adapter for desktop apps. Needs the LinuxLocator that owns the handles.

    Clicks and scrolls are asked of the app itself. The pointer is the last resort.
    """

    def __init__(
        self,
        locator: Any | None = None,
        *,
        portal: Any | None = None,
        launcher: Any | None = None,
        **kw: Any,
    ) -> None:
        self.locator = locator
        self.portal = portal if portal is not None else Portal()
        self._launch = launcher or _launch_app
        self._options = kw

    def open(self, target: str) -> ActionResult:
        def action() -> None:
            if not self._launch(target):
                raise ActionError("unsupported")

        return run("gio.launch", action, _classify)

    def click(self, el: Element, button: str = "left", count: int = 1) -> ActionResult:
        """Run the element's own action; use the mouse only if it has none."""
        def action() -> str:
            node = require(self.locator, el, "click")
            if button != "left":
                raise ActionError("unsupported")
            method = self._activate(node, el)
            if method is None:
                self._point_and_click(node, el, count)
                return "portal.pointer"
            for _ in range(count - 1):
                self._activate(node, el)
            return method

        return run("atspi.action", action, _classify)

    def _activate(self, node: Any, el: Element) -> str | None:
        """Press `node` without the pointer. None if it offers no way to."""
        iface = node.get_action_iface()
        if iface is not None and iface.get_n_actions():
            names = [str(iface.get_action_name(i)).lower() for i in range(iface.get_n_actions())]
            if any(name in names for name in _ACTION_NAMES["click"] + _ACTION_NAMES["toggle"]):
                self._do_action(node, "toggle" if "toggle" in names else "click")
                return "atspi.action"
        # Selecting a tab shows its page. Selecting a list row only highlights it.
        parent = node.get_parent()
        selection = parent.get_selection_iface() if parent is not None else None
        if el.role == "tab" and selection is not None:
            if selection.select_child(node.get_index_in_parent()):
                return "atspi.selection"
        if el.role in ("textbox", "combobox") and _grab_focus(node):
            return "atspi.grab_focus"
        return None

    def _point_and_click(self, node: Any, el: Element, count: int) -> None:
        """Click the middle of the element with the mouse."""
        if el.bbox is None:
            raise ActionError("unsupported")
        x, y, width, height = el.bbox
        if width <= 0 or height <= 0:
            raise ActionError("not_actionable")
        pid = node.get_process_id()
        self.portal.start()  # asks for permission now, which takes the focus away
        deadline = time.monotonic() + FOCUS_BACK_S
        while True:  # the pointer hits whatever is on top, so wait for our window
            frame = self.locator.focused_frame()
            if frame is not None and frame[0] == pid:
                break
            if time.monotonic() >= deadline:
                raise ActionError("not_actionable")
            time.sleep(0.2)
        left, top, frame_width, frame_height = frame[1]
        across, down = x + width / 2, y + height / 2
        if not (0 <= across < frame_width and 0 <= down < frame_height):
            raise ActionError("not_actionable")  # scrolled out of the window
        self.portal.click(left + across, top + down, "left", count)

    def _do_action(self, node: Any, kind: str) -> None:
        iface = node.get_action_iface()
        if iface is None:
            raise ActionError("unsupported")
        names = [str(iface.get_action_name(i)).lower() for i in range(iface.get_n_actions())]
        for wanted in _ACTION_NAMES[kind]:
            if wanted in names:
                if not iface.do_action(names.index(wanted)):
                    raise ActionError("not_actionable")
                return
        raise ActionError("unsupported")

    def type(self, el: Element, text: str, clear: bool = True, submit: bool = False) -> ActionResult:
        def action() -> str:
            node = require(self.locator, el, "type")
            focused = _grab_focus(node)
            editable = node.get_editable_text_iface()
            method = "atspi.editable_text"
            if editable is not None:
                if clear:
                    done = editable.set_text_contents(text)
                else:
                    end = node.get_text_iface().get_character_count()
                    done = editable.insert_text(end, text, len(text.encode()))
                if not done:
                    raise ActionError("not_actionable")
            else:
                # Keys go to whatever has focus, so only send them if we got it.
                if not focused:
                    raise ActionError("not_actionable")
                if clear:
                    self.portal.press("ctrl+a")
                self.portal.type_text(text)
                method = "portal.keyboard"
            if submit:
                if not focused:
                    raise ActionError("not_actionable")
                self.portal.press("enter")
            return method

        return run("atspi.editable_text", action, _classify)

    def press(self, keys: str) -> ActionResult:
        return run("portal.keyboard", lambda: self.portal.press(keys), _classify)

    def scroll(self, el: Element | None = None, direction: str = "down", amount: float = 1) -> ActionResult:
        """Move the app's scrollbar. Apps that expose none get Page Up / Page Down keys."""
        def action() -> str:
            node = require(self.locator, el) if el is not None else None
            if direction == "into_view":
                if node is None:
                    raise ActionError("unsupported")
                from gi.repository import Atspi

                try:
                    if node.get_component_iface().scroll_to(Atspi.ScrollType.ANYWHERE):
                        return "atspi.scroll_to"
                except Exception:  # GTK4 does not implement it
                    pass
                self._reveal(node)
                return "atspi.value"
            if direction not in ("up", "down", "top", "bottom"):
                raise ActionError("unsupported")
            bar = self.locator.scrollbar(node) if self.locator is not None else None
            if bar is not None:
                moved = self._move(bar, direction, amount)
                if moved:
                    return "atspi.value"
                if moved is None:
                    raise ActionError("not_actionable")  # already at that end
            if direction in ("top", "bottom"):
                self.portal.press("ctrl+home" if direction == "top" else "ctrl+end")
            else:
                for _ in range(max(1, round(amount))):
                    self.portal.press("pageup" if direction == "up" else "pagedown")
            return "portal.keyboard"

        return run("atspi.value", action, _classify)

    def _reveal(self, node: Any) -> None:
        """Move the scrollbar around `node` until the node is inside the view."""
        from gi.repository import Atspi

        bar = self.locator.scrollbar(node)
        if bar is None:
            raise ActionError("unsupported")

        def box(item: Any) -> Any:
            item.clear_cache_single()
            return item.get_component_iface().get_extents(Atspi.CoordType.WINDOW)

        target, view, value = box(node), box(bar), bar.get_value_iface()
        offset = (target.y + target.height / 2) - (view.y + view.height / 2)
        wanted = value.get_current_value() + offset
        value.set_current_value(min(value.get_maximum_value(),
                                    max(value.get_minimum_value(), wanted)))
        time.sleep(0.2)  # the app lays out again before it reports new positions
        target = box(node)
        if target.y + target.height <= view.y or target.y >= view.y + view.height:
            raise ActionError("not_actionable")

    def _move(self, bar: Any, direction: str, amount: float) -> bool | None:
        """Set a scrollbar's value. None if already there, False if the app ignored it."""
        value = bar.get_value_iface()
        low, high = value.get_minimum_value(), value.get_maximum_value()
        now = value.get_current_value()
        if direction in ("top", "bottom"):
            wanted = low if direction == "top" else high
        else:
            # The scrollbar is about as tall as the view it scrolls.
            height = bar.get_component_iface().get_size().y
            step = height * SCROLL_PAGE * amount
            wanted = min(high, max(low, now + (step if direction == "down" else -step)))
        if wanted == now:
            return None
        value.set_current_value(wanted)
        return value.get_current_value() != now

    def select(self, el: Element, option: str) -> ActionResult:
        def action() -> None:
            node = require(self.locator, el)
            if "enabled" not in el.states:
                raise ActionError("not_actionable")
            found = self._find_option(node, option.strip().lower())
            if found is None:
                raise ActionError("unsupported")
            parent, index, child = found
            selection = parent.get_selection_iface()
            if selection is not None:
                if not selection.select_child(index):
                    raise ActionError("not_actionable")
            else:
                self._do_action(child, "click")

        return run("atspi.selection", action, _classify)

    def _find_option(self, node: Any, wanted: str, depth: int = 3) -> tuple[Any, int, Any] | None:
        for index in range(node.get_child_count()):
            child = node.get_child_at_index(index)
            if child is None:
                continue
            if (child.get_name() or "").strip().lower() == wanted:
                return node, index, child
            if depth > 1:
                found = self._find_option(child, wanted, depth - 1)
                if found is not None:
                    return found
        return None

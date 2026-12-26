"""Linux executor adapter: AT-SPI first, xdg-desktop-portal for keys and scrolling."""

from __future__ import annotations

from typing import Any

from ..types import ActionResult, Element
from .common import ActionError, require, run
from .portal import Portal

# AT-SPI action names that stand for each of our actions.
_ACTION_NAMES = {
    "click": ("click", "press", "activate", "jump"),
    "toggle": ("toggle", "click", "activate"),
}


def _classify(exc: Exception) -> str:
    if isinstance(exc, (ImportError, ValueError, PermissionError)):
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

    Pointer clicks without an AT-SPI action are not possible: Wayland does not
    tell clients where a window is on screen.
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
        def action() -> None:
            node = require(self.locator, el, "click")
            if button != "left" or count != 1:
                raise ActionError("unsupported")
            self._do_action(node, "toggle" if "toggle" in el.actions else "click")

        return run("atspi.action", action, _classify)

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

    def scroll(self, el: Element | None = None, direction: str = "down", amount: int = 1) -> ActionResult:
        def action() -> str:
            node = require(self.locator, el) if el is not None else None
            if direction == "into_view":
                if node is None:
                    raise ActionError("unsupported")
                from gi.repository import Atspi

                if not node.get_component_iface().scroll_to(Atspi.ScrollType.ANYWHERE):
                    raise ActionError("unsupported")
                return "atspi.scroll_to"
            if direction not in ("up", "down"):
                raise ActionError("unsupported")
            self.portal.scroll(amount if direction == "down" else -amount)
            return "portal.pointer"

        return run("portal.pointer", action, _classify)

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

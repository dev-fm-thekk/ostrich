"""Linux AT-SPI locator adapter."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from ..types import BBox, Candidate, Element, Fingerprint, Query, Role, Snapshot
from .common import (
    finalize_snapshot,
    heal_with_snapshot,
    normalize_name,
    score_snapshot,
    strip_mnemonic,
)

_ROLE_MAP: dict[str, Role] = {
    "PUSH_BUTTON": Role.BUTTON,
    "BUTTON": Role.BUTTON,
    "TOGGLE_BUTTON": Role.BUTTON,
    "LINK": Role.LINK,
    "TEXT": Role.TEXTBOX,
    "ENTRY": Role.TEXTBOX,
    "PASSWORD_TEXT": Role.TEXTBOX,
    "SPIN_BUTTON": Role.TEXTBOX,
    "CHECK_BOX": Role.CHECKBOX,
    "CHECK_MENU_ITEM": Role.CHECKBOX,
    "RADIO_BUTTON": Role.RADIO,
    "RADIO_MENU_ITEM": Role.RADIO,
    "COMBO_BOX": Role.COMBOBOX,
    "OPTION": Role.OPTION,
    "MENU_ITEM": Role.MENUITEM,
    "PAGE_TAB": Role.TAB,
    "LIST_ITEM": Role.LISTITEM,
    "HEADING": Role.HEADING,
    "LABEL": Role.TEXT,
    "STATIC": Role.TEXT,
    "IMAGE": Role.IMAGE,
    "ICON": Role.IMAGE,
}

_WRAPPER_ROLES = frozenset(
    {
        "PANEL",
        "FILLER",
        "SCROLL_PANE",
        "VIEWPORT",
        "SPLIT_PANE",
        "INTERNAL_FRAME",
        "GLASS_PANE",
        "LAYERED_PANE",
        "ROOT_PANE",
    }
)

_ACTION_MAP: dict[str, str] = {
    "click": "click",
    "press": "click",
    "activate": "click",
    "jump": "click",
    "toggle": "toggle",
    "expand or contract": "toggle",
    "select": "select",
}


# Upper bound on nodes visited, so a huge table cannot stall a snapshot.
MAX_VISITED_NODES = 5000


def _load_atspi() -> Any:
    """Lazily import gi.repository.Atspi so non-Linux environments never need it."""
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    return Atspi


def _role_key(raw_role: Any) -> str:
    """Extract normalized uppercase AT-SPI role name (e.g. 'PUSH_BUTTON')."""
    if hasattr(raw_role, "value_nick"):
        return str(raw_role.value_nick).upper().replace("-", "_").replace(" ", "_")
    text = str(raw_role)
    if "ATSPI_ROLE_" in text:
        text = text.split("ATSPI_ROLE_", 1)[1].split(" ", 1)[0]
    elif "." in text:
        text = text.rsplit(".", 1)[-1]
    return text.upper().replace("-", "_").replace(" ", "_")


def _safe_call(fn: Any, default: Any = None) -> Any:
    try:
        return fn()
    except Exception:
        return default


class LinuxLocator:
    """Locator adapter targeting Linux desktop apps via AT-SPI."""

    def __init__(
        self,
        *,
        desktop: Any | None = None,
        atspi: Any | None = None,
        **kw: Any,
    ) -> None:
        self._desktop = desktop
        self._atspi = atspi
        self._options = kw
        self._handles: dict[str, Any] = {}
        self._last_snapshot: Snapshot | None = None
        self._last_window_size: tuple[float, float] | None = None
        self._generation = 0

    def resolve(self, element_id: str) -> Any | None:
        return self._handles.get(element_id)

    def get_accessible(self, element_id: str) -> Any | None:
        """Return the AT-SPI accessible object for a session-local element id."""
        return self._handles.get(element_id)

    def _ensure_atspi(self) -> tuple[Any, Any]:
        atspi = self._atspi
        if atspi is None:
            atspi = _load_atspi()
            self._atspi = atspi
        desktop = self._desktop
        if desktop is None:
            desktop = atspi.get_desktop(0)
        return atspi, desktop

    def _extract_states(self, node: Any, atspi: Any) -> tuple[bool, frozenset[str]]:
        state_set = _safe_call(node.get_state_set)
        if state_set is None:
            return True, frozenset()

        state_type = atspi.StateType
        showing = bool(_safe_call(lambda: state_set.contains(state_type.SHOWING), True))

        mapped: set[str] = set()
        checks = (
            ("enabled", getattr(state_type, "ENABLED", None)),
            ("focused", getattr(state_type, "FOCUSED", None)),
            ("checked", getattr(state_type, "CHECKED", None)),
            ("expanded", getattr(state_type, "EXPANDED", None)),
            ("selected", getattr(state_type, "SELECTED", None)),
            ("editable", getattr(state_type, "EDITABLE", None)),
        )
        for label, st in checks:
            if st is not None and _safe_call(lambda s=st: state_set.contains(s), False):
                mapped.add(label)
        # GTK4 reports only SENSITIVE for a usable control, never ENABLED.
        sensitive = getattr(state_type, "SENSITIVE", None)
        if sensitive is not None and _safe_call(lambda: state_set.contains(sensitive), False):
            mapped.add("enabled")
        return showing, frozenset(mapped)

    def _extract_bbox(self, node: Any, atspi: Any) -> BBox | None:
        comp = _safe_call(node.get_component_iface)
        if comp is None:
            return None
        ext = _safe_call(lambda: comp.get_extents(atspi.CoordType.WINDOW))
        if ext is None:
            return None
        return (float(ext.x), float(ext.y), float(ext.width), float(ext.height))

    def _extract_actions(
        self, node: Any, role: Role, states: frozenset[str]
    ) -> frozenset[str]:
        actions: set[str] = set()
        action_iface = _safe_call(node.get_action_iface)
        if action_iface is not None:
            count = _safe_call(action_iface.get_n_actions, 0) or 0
            for i in range(count):
                raw = _safe_call(lambda idx=i: action_iface.get_action_name(idx), "")
                if not raw:
                    continue
                norm = _ACTION_MAP.get(str(raw).strip().lower())
                if norm:
                    actions.add(norm)
        if "editable" in states or role == Role.TEXTBOX:
            actions.add("type")
        if role in (Role.CHECKBOX, Role.RADIO) and actions:
            actions.add("toggle")
        return frozenset(actions)

    def _extract_value(self, node: Any, atspi: Any, editable: bool) -> str | None:
        text_iface = _safe_call(node.get_text_iface)
        if text_iface is not None:
            char_count = _safe_call(text_iface.get_character_count, 0) or 0
            if char_count > 0:
                # text_iface.get_text() is shadowed in PyGObject; call through the interface.
                txt = _safe_call(lambda: atspi.Text.get_text(node, 0, char_count))
                if txt is not None:
                    return str(txt)
            elif editable:
                return ""
        value_iface = _safe_call(node.get_value_iface)
        if value_iface is not None:
            val = _safe_call(value_iface.get_current_value)
            if val is not None:
                return str(val)
        return None

    def _windows(self, desktop: Any) -> list[Any]:
        windows: list[Any] = []
        for i in range(_safe_call(desktop.get_child_count, 0) or 0):
            app = _safe_call(lambda idx=i: desktop.get_child_at_index(idx))
            if app is None:
                continue
            for j in range(_safe_call(app.get_child_count, 0) or 0):
                win = _safe_call(lambda idx=j: app.get_child_at_index(idx))
                if win is not None:
                    windows.append(win)
        return windows

    def _is_active(self, window: Any, atspi: Any) -> bool:
        states = _safe_call(window.get_state_set)
        return states is not None and bool(
            _safe_call(lambda: states.contains(atspi.StateType.ACTIVE), False)
        )

    def _in_view(self, bbox: BBox | None, win_size: tuple[float, float] | None) -> bool:
        if bbox is None or win_size is None:
            return True
        win_w, win_h = win_size
        if win_w <= 0 or win_h <= 0:
            return True
        x, y, w, h = bbox
        return (x + w) > 0 and (y + h) > 0 and x < win_w and y < win_h

    def snapshot(self, scope: str = "active_window") -> Snapshot:
        """Waslk the AT-SPI tree, prune, normalize, and return a Snaphot."""
        atspi, desktop = self._ensure_atspi()
        self._handles.clear()
        self._generation += 1

        # Walking starts at windows: application nodes have no SHOWING state or size.
        roots = self._windows(desktop)
        if scope == "active_window":
            roots = [w for w in roots if self._is_active(w, atspi)][:1]

        win_size: tuple[float, float] | None = None
        collected: list[Element] = []
        counter = 0
        visited = 0

        def walk(node: Any, path: tuple[tuple[str, str], ...]) -> None:
            nonlocal counter, visited
            if visited >= MAX_VISITED_NODES:
                return
            visited += 1
            showing, states = self._extract_states(node, atspi)
            if not showing:
                return

            rkey = _role_key(_safe_call(node.get_role, "OTHER"))
            role = _ROLE_MAP.get(rkey, Role.OTHER)
            if rkey == "TEXT" and "editable" not in states:
                role = Role.TEXT
            name = str(_safe_call(node.get_name, "") or "")
            if role in (Role.BUTTON, Role.MENUITEM):
                name_norm = normalize_name(strip_mnemonic(name))
            else:
                name_norm = normalize_name(name)
            description = str(_safe_call(node.get_description, "") or "")
            bbox = self._extract_bbox(node, atspi)
            actions = self._extract_actions(node, role, states)

            # Passwords are never read: snapshots are given to the model.
            if rkey == "PASSWORD_TEXT":
                states = states | {"protected"}
                value = None
            else:
                value = self._extract_value(node, atspi, "editable" in states)

            zero_size = bbox is not None and (bbox[2] <= 0 or bbox[3] <= 0)
            empty_wrapper = (
                rkey in _WRAPPER_ROLES
                and not name_norm
                and not description
                and not actions
                and value is None
            )

            next_path = path
            if not zero_size and not empty_wrapper:
                counter += 1
                el_id = f"l{self._generation}.{counter}"
                self._handles[el_id] = node
                collected.append(
                    Element(
                        id=el_id,
                        role=role,
                        name=name,
                        description=description,
                        value=value,
                        states=states,
                        actions=actions,
                        bbox=bbox,
                        path=path,
                        in_view=self._in_view(bbox, win_size),
                        name_norm=name_norm,
                    )
                )
                next_path = (path + ((str(role), name_norm),))[-4:]

            for i in range(_safe_call(node.get_child_count, 0) or 0):
                child = _safe_call(lambda idx=i: node.get_child_at_index(idx))
                if child is not None:
                    walk(child, next_path)

        for root in roots:
            bbox = self._extract_bbox(root, atspi)
            win_size = (bbox[2], bbox[3]) if bbox and bbox[2] > 0 and bbox[3] > 0 else None
            walk(root, ())
        self._last_window_size = win_size if scope == "active_window" else None

        snap = finalize_snapshot(collected, scope=scope)
        if not roots:
            snap = replace(snap, reason="no active window")
        elif scope == "active_window" and len(snap.elements) <= 1:
            snap = replace(snap, reason="window exposes no controls (accessibility off?)")
        if visited >= MAX_VISITED_NODES:
            snap = replace(snap, truncated=True)
        self._last_snapshot = snap
        return snap

    def find(self, query: Query, k: int = 5) -> list[Candidate]:
        """Score and return top-k matching Candidates from the latest snapshot."""
        snap = self._last_snapshot if self._last_snapshot is not None else self.snapshot()
        return score_snapshot(
            snap, query, k=k, window_size=self._last_window_size
        )

    def heal(self, fp: Fingerprint, query: Query) -> list[Candidate]:
        """Take a fresh snapshot and walk the L0-L4 self-healing ladder."""
        snap = self.snapshot()
        return heal_with_snapshot(
            snap, fp, query, window_size=self._last_window_size
        )

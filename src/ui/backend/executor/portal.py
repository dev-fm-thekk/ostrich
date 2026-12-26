"""Keyboard and scroll input through xdg-desktop-portal RemoteDesktop.

GNOME shows a consent dialog the first time a session is started.
"""

from __future__ import annotations

import itertools
import time
from typing import Any

_BUS = "org.freedesktop.portal.Desktop"
_PATH = "/org/freedesktop/portal/desktop"
_IFACE = "org.freedesktop.portal.RemoteDesktop"
_CONSENT_TIMEOUT_S = 60

_KEYSYMS = {
    "enter": 0xFF0D, "return": 0xFF0D, "tab": 0xFF09, "escape": 0xFF1B, "esc": 0xFF1B,
    "backspace": 0xFF08, "delete": 0xFFFF, "home": 0xFF50, "left": 0xFF51, "up": 0xFF52,
    "right": 0xFF53, "down": 0xFF54, "pageup": 0xFF55, "pagedown": 0xFF56, "end": 0xFF57,
    "space": 0x20, "shift": 0xFFE1, "ctrl": 0xFFE3, "control": 0xFFE3, "alt": 0xFFE9,
    "super": 0xFFEB, "meta": 0xFFEB, **{f"f{n}": 0xFFBD + n for n in range(1, 13)},
}


def keysym(key: str) -> int:
    """X keysym for a key name or a single character."""
    if key.lower() in _KEYSYMS:
        return _KEYSYMS[key.lower()]
    if key == "\n":
        return _KEYSYMS["enter"]
    if len(key) != 1:
        raise ValueError(f"unknown key: {key!r}")
    code = ord(key)
    return code if 0x20 <= code <= 0xFF else 0x01000000 | code


class Portal:
    """One RemoteDesktop session, created on first use."""

    def __init__(self) -> None:
        self._bus: Any | None = None
        self._session: str | None = None
        self._tokens = itertools.count()

    def _request(self, method: str, signature: str, args: tuple, options: dict) -> dict:
        from gi.repository import Gio, GLib

        token = f"ostrich{next(self._tokens)}"
        sender = self._bus.get_unique_name()[1:].replace(".", "_")
        response: list = []
        loop = GLib.MainLoop()

        def on_response(*signal: Any) -> None:
            response.extend(signal[5].unpack())
            loop.quit()

        subscription = self._bus.signal_subscribe(
            _BUS, "org.freedesktop.portal.Request", "Response",
            f"{_PATH}/request/{sender}/{token}", None, Gio.DBusSignalFlags.NONE,
            on_response,
        )
        timeout = GLib.timeout_add_seconds(_CONSENT_TIMEOUT_S, loop.quit)
        try:
            options = {**options, "handle_token": GLib.Variant("s", token)}
            self._bus.call_sync(
                _BUS, _PATH, _IFACE, method, GLib.Variant(signature, (*args, options)),
                None, Gio.DBusCallFlags.NONE, -1, None,
            )
            loop.run()
        finally:
            self._bus.signal_unsubscribe(subscription)
            if response:
                GLib.source_remove(timeout)
        if not response or response[0] != 0:
            raise PermissionError(f"portal {method} was not granted")
        return response[1]

    def _start(self) -> None:
        if self._session is not None:
            return
        from gi.repository import Gio, GLib

        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        token = f"ostrich_session{next(self._tokens)}"
        session = self._request(
            "CreateSession", "(a{sv})", (), {"session_handle_token": GLib.Variant("s", token)}
        )["session_handle"]
        self._request("SelectDevices", "(oa{sv})", (session,), {"types": GLib.Variant("u", 3)})
        self._request("Start", "(osa{sv})", (session, ""), {})
        self._session = session

    def _notify(self, method: str, signature: str, *args: Any) -> None:
        from gi.repository import Gio, GLib

        self._bus.call_sync(
            _BUS, _PATH, _IFACE, method, GLib.Variant(signature, (self._session, {}, *args)),
            None, Gio.DBusCallFlags.NONE, -1, None,
        )

    def _key(self, code: int, pressed: bool) -> None:
        self._notify("NotifyKeyboardKeysym", "(oa{sv}iu)", code, int(pressed))
        time.sleep(0.005)

    def press(self, keys: str) -> None:
        codes = [keysym(k) for k in keys.split("+")]  # validate before opening a session
        self._start()
        held: list[int] = []
        try:
            for code in codes:
                self._key(code, True)
                held.append(code)
        finally:
            for code in reversed(held):  # never leave a modifier stuck
                self._key(code, False)

    def type_text(self, text: str) -> None:
        codes = [keysym(c) for c in text]
        self._start()
        for code in codes:
            self._key(code, True)
            self._key(code, False)

    def scroll(self, steps: int) -> None:
        self._start()
        self._notify("NotifyPointerAxisDiscrete", "(oa{sv}ui)", 0, steps)

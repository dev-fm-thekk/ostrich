"""Keyboard and pointer input through xdg-desktop-portal RemoteDesktop.

GNOME shows a consent dialog the first time a session is started.
"""

from __future__ import annotations

import itertools
import time
from typing import Any

_BUS = "org.freedesktop.portal.Desktop"
_PATH = "/org/freedesktop/portal/desktop"
_IFACE = "org.freedesktop.portal.RemoteDesktop"
_SESSION = "org.freedesktop.portal.Session"
_SCREENCAST = "org.freedesktop.portal.ScreenCast"
_CONSENT_TIMEOUT_S = 180
_KEYBOARD_AND_POINTER = 3
_MONITOR_SOURCE = 1
_BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}  # evdev codes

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


def _ask_user() -> None:
    """Say what to do: GNOME's window can be missed, and Share starts out disabled."""
    print("\a  WAITING FOR YOU: in GNOME's 'Remote Desktop' window, turn on 'Allow Remote "
          "Interaction', choose your screen, then press Share.\n  Press the Super key if you "
          "cannot see it.", flush=True)


class Portal:
    """One RemoteDesktop session, created on first use."""

    def __init__(self) -> None:
        self._bus: Any | None = None
        self._session: str | None = None
        self._streams: list = []  # shared screens, which pointer positions refer to
        self._tokens = itertools.count()

    def _request(self, method: str, signature: str, args: tuple, options: dict,
                 iface: str = _IFACE) -> dict:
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
                _BUS, _PATH, iface, method, GLib.Variant(signature, (*args, options)),
                None, Gio.DBusCallFlags.NONE, -1, None,
            )
            loop.run()
        finally:
            self._bus.signal_unsubscribe(subscription)
            if response:
                GLib.source_remove(timeout)
        if not response:
            raise PermissionError(f"nobody answered GNOME's permission window ({method})")
        if response[0] != 0:
            raise PermissionError(f"permission was refused or cancelled ({method})")
        return response[1]

    def start(self) -> None:
        """Ask for keyboard permission now, if it has not been given yet."""
        self._start()

    def _start(self) -> None:
        if self._session is not None:
            return
        from gi.repository import Gio, GLib

        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        token = f"ostrich_session{next(self._tokens)}"
        session = self._request(
            "CreateSession", "(a{sv})", (), {"session_handle_token": GLib.Variant("s", token)}
        )["session_handle"]
        self._session = session
        try:
            self._request("SelectDevices", "(oa{sv})", (session,),
                          {"types": GLib.Variant("u", _KEYBOARD_AND_POINTER)})
            # A screen is shared only so the pointer can be placed; it is never read.
            self._request("SelectSources", "(oa{sv})", (session,),
                          {"types": GLib.Variant("u", _MONITOR_SOURCE)}, iface=_SCREENCAST)
            _ask_user()
            started = self._request("Start", "(osa{sv})", (session, ""), {})
            self._streams = started.get("streams", [])
        except Exception:
            self._stop()  # also closes the permission window, so none pile up
            raise

    def _stop(self) -> None:
        if self._session is None:
            return
        from gi.repository import Gio

        self._bus.call_sync(_BUS, self._session, _SESSION, "Close", None, None,
                            Gio.DBusCallFlags.NONE, -1, None)
        self._session = None
        self._streams = []

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        """Click at a position on the screen."""
        code = _BUTTONS[button]
        self._start()
        for node, properties in self._streams:
            left, top = properties.get("position", (0, 0))
            width, height = properties.get("size", (0, 0))
            if left <= x < left + width and top <= y < top + height:
                break
        else:
            raise ValueError("position is not on the shared screen")
        self._notify("NotifyPointerMotionAbsolute", "(oa{sv}udd)",
                     node, float(x - left), float(y - top))
        time.sleep(0.05)
        for _ in range(count):
            self._notify("NotifyPointerButton", "(oa{sv}iu)", code, 1)
            time.sleep(0.02)
            self._notify("NotifyPointerButton", "(oa{sv}iu)", code, 0)
            time.sleep(0.05)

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

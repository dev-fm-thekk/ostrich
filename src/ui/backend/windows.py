"""Window switching and tiling on GNOME, through the `gdbus` command line tool.

GNOME on Wayland does not let clients manage windows, so this calls the
"Window Calls" shell extension (window-calls@domandoman.xyz).
"""

from __future__ import annotations

import ast
import json
import subprocess
import time
from dataclasses import dataclass
from typing import Callable

_DEST = "org.gnome.Shell"
_PATH = "/org/gnome/Shell/Extensions/Windows"
_IFACE = "org.gnome.Shell.Extensions.Windows"
_SETTLE_S = 0.15
_SETTLE_TRIES = 20

# Where a window goes, as (left, top, width, height) shares of the usable screen.
LAYOUTS = {
    "left": (0, 0, 1 / 2, 1), "right": (1 / 2, 0, 1 / 2, 1),
    "top": (0, 0, 1, 1 / 2), "bottom": (0, 1 / 2, 1, 1 / 2),
    "top-left": (0, 0, 1 / 2, 1 / 2), "top-right": (1 / 2, 0, 1 / 2, 1 / 2),
    "bottom-left": (0, 1 / 2, 1 / 2, 1 / 2), "bottom-right": (1 / 2, 1 / 2, 1 / 2, 1 / 2),
    "left-3/4": (0, 0, 3 / 4, 1), "right-3/4": (1 / 4, 0, 3 / 4, 1),
    "top-3/4": (0, 0, 1, 3 / 4), "bottom-3/4": (0, 1 / 4, 1, 3 / 4),
}
FULL = "full"

# Layouts used to split the screen between 2, 3 or 4 windows.
SPLITS = {
    2: ("left", "right"),
    3: ("left", "top-right", "bottom-right"),
    4: ("top-left", "top-right", "bottom-left", "bottom-right"),
}

Rect = tuple[int, int, int, int]


class WindowError(Exception):
    """The window call failed; the message says why."""


@dataclass(frozen=True)
class Window:
    id: int
    app: str  # wm_class, e.g. "google-chrome"
    title: str
    pid: int
    focus: bool = False


def rect_for(layout: str, area: Rect) -> Rect:
    """The pixels of `layout` inside the usable area. Neighbours meet without gaps."""
    x, y, width, height = area
    left, top, w, h = LAYOUTS[layout]
    x0, y0 = round(width * left), round(height * top)
    return x + x0, y + y0, round(width * (left + w)) - x0, round(height * (top + h)) - y0


def _gdbus(method: str, *args: str) -> str:
    command = ["gdbus", "call", "--session", "--dest", _DEST, "--object-path", _PATH,
               "--method", f"{_IFACE}.{method}", "--", *args]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WindowError(f"gdbus could not run: {exc}") from exc
    if done.returncode != 0:
        if "UnknownMethod" in done.stderr or "does not exist" in done.stderr:
            raise WindowError("the Window Calls GNOME extension is not enabled")
        raise WindowError(done.stderr.strip() or f"gdbus exited with {done.returncode}")
    return done.stdout.strip()


class Windows:
    """List, switch and tile windows. `call` can be replaced for tests."""

    def __init__(self, call: Callable[..., str] = _gdbus) -> None:
        self._call = call

    def _json(self, method: str, *args: str):
        reply = self._call(method, *args)
        try:
            return json.loads(ast.literal_eval(reply)[0])  # a GVariant tuple: ('...',)
        except (ValueError, SyntaxError, IndexError, TypeError) as exc:
            raise WindowError(f"unexpected reply from {method}") from exc

    def list(self) -> list[Window]:
        """Normal application windows, bottom of the stack first."""
        return [Window(w["id"], w.get("wm_class") or "", w.get("title") or "",
                       w.get("pid") or 0, bool(w.get("focus")))
                for w in self._json("List") if w.get("window_type", 0) == 0]

    def activate(self, window: Window) -> None:
        """Switch to a window, restoring it if it was minimized."""
        self._call("Unminimize", str(window.id))
        self._call("Activate", str(window.id))

    def minimize(self, window: Window) -> None:
        self._call("Minimize", str(window.id))

    def rect(self, window: Window) -> Rect:
        found = self._json("GetFrameRect", str(window.id))
        return found["x"], found["y"], found["width"], found["height"]

    def _settled(self, window: Window) -> Rect:
        """The frame once it stops changing: moves are animated and asynchronous."""
        last = None
        for _ in range(_SETTLE_TRIES):
            time.sleep(_SETTLE_S)
            now = self.rect(window)
            if now == last:
                break
            last = now
        return now

    def place(self, window: Window, layout: str) -> tuple[Rect, Rect]:
        """Tile a window. Returns (rectangle asked for, rectangle it ended up with).

        The two differ when the app has a minimum size.
        """
        self.activate(window)
        # A maximized window fills the usable screen, so it tells us how big that is
        # without guessing at the size of the top bar and dock.
        self._call("Maximize", str(window.id))
        area = self._settled(window)
        if layout == FULL:
            return area, area
        wanted = rect_for(layout, area)
        self._call("Unmaximize", str(window.id))
        self._settled(window)
        self._call("MoveResize", str(window.id), *(str(n) for n in wanted))
        return wanted, self._settled(window)

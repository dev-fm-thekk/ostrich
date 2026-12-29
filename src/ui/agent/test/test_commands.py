"""Scroll and window command parsing and tiling geometry. No model or screen needed."""

import json

import pytest

from ui.agent.commands import command, match_window, parse_layout, parse_scroll
from ui.backend.windows import Window, Windows, rect_for


@pytest.mark.parametrize("text, expected", [
    ("scroll down", ("down", 1, "")),
    ("scroll up twice", ("up", 2, "")),
    ("scroll down a bit", ("down", 0.4, "")),
    ("page down", ("down", 1, "")),
    ("scroll to the bottom", ("bottom", 1, "")),
    ("scroll to references", ("into_view", 1, "references")),
    ("click the scroll button", None),
])
def test_scroll_wording(text, expected):
    assert parse_scroll(text) == expected


@pytest.mark.parametrize("text, layout, name", [
    ("chrome to the left half", "left", "chrome"),
    ("window to the top right quarter", "top-right", ""),
    ("left 3/4", "left-3/4", ""),
    ("terminal right three quarters", "right-3/4", "terminal"),
    ("4/4", "full", ""),
    ("bottom-left", "bottom-left", ""),
    ("to the next page", None, "next page"),
])
def test_layout_wording(text, layout, name):
    assert parse_layout(text) == (layout, name)


def test_tiles_meet_exactly_on_odd_sizes():
    area = (0, 27, 1365, 741)
    left, right = rect_for("left", area), rect_for("right", area)
    assert left[0] + left[2] == right[0] and right[0] + right[2] == 1365
    assert rect_for("right-3/4", area)[0] + rect_for("right-3/4", area)[2] == 1365


def reply(data):
    return repr((json.dumps(data),))


class Shell:
    """Stands in for gdbus: remembers calls and keeps one rectangle per window."""

    def __init__(self):
        self.calls, self.rects = [], {}
        self.windows = [
            {"id": 1, "wm_class": "gnome-terminal-server", "title": "home", "pid": 10, "focus": True},
            {"id": 2, "wm_class": "google-chrome", "title": "It's a \"page\"", "pid": 20},
            {"id": 3, "wm_class": "org.gnome.TextEditor", "title": "notes", "pid": 30},
        ]

    def __call__(self, method, *args):
        self.calls.append((method, *args))
        if method == "List":
            return reply(self.windows)
        if method == "Maximize":
            self.rects[args[0]] = (0, 0, 1920, 1080)
        if method == "MoveResize":
            self.rects[args[0]] = tuple(map(int, args[1:]))
        if method == "GetFrameRect":
            return reply(dict(zip(("x", "y", "width", "height"), self.rects[args[0]])))
        return "()"


class Desktop:
    def __init__(self, shell):
        self.windows, self.home_window, self.target = Windows(shell), 1, None

    def open(self, instruction):
        return None


@pytest.fixture
def desktop(monkeypatch):
    monkeypatch.setattr("ui.backend.windows.time.sleep", lambda s: None)
    return Desktop(Shell())


def moves(desktop):
    return [c[1:] for c in desktop.windows._call.calls if c[0] == "MoveResize"]


def test_split_puts_two_windows_side_by_side(desktop):
    assert command("split chrome and text editor", None, desktop).ok
    assert moves(desktop) == [("2", "0", "0", "960", "1080"), ("3", "960", "0", "960", "1080")]


def test_tiling_without_a_name_takes_the_last_used_window(desktop):
    assert command("move window to the left 3/4", None, desktop).ok
    assert moves(desktop) == [("3", "0", "0", "1440", "1080")]
    assert desktop.target == 30


def test_switching(desktop):
    assert command("switch to chrome", None, desktop).ok
    assert desktop.target == 20
    assert command("switch to dark mode", None, desktop) is None  # left to the model
    assert command("move to the next page", None, desktop) is None
    assert command("move to the top", None, desktop) is None


def test_window_names(desktop):
    windows = desktop.windows.list()
    assert match_window("chrome", windows).id == 2
    assert match_window("terminal", windows).id == 1
    assert match_window("spotify", windows) is None


def test_a_bare_position_tiles_the_current_window(desktop):
    assert command("window right three quarters", None, desktop).ok
    assert moves(desktop) == [("3", "480", "0", "1440", "1080")]

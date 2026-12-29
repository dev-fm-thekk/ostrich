"""Instructions that need no model: open an app, scroll, switch and tile windows.

Anything not recognised returns None and goes on to locate -> execute -> verify.
"""

from __future__ import annotations

import contextlib
import io
import re

from ui.agent.nodes import State, _scores
from ui.backend.main import UI
from ui.backend.windows import FULL, SPLITS, Window, WindowError

# How far a tiled window may be from what was asked (terminals snap to whole cells).
TOLERANCE_PX = 40

_SCROLL = re.compile(r"^\s*(?:please\s+)?(?:scroll|page(?=\s+(?:up|down)\b))\b(.*)$", re.IGNORECASE)
_SCROLL_WORDS = frozenset("""up down the a bit little slightly more again page screen once twice
thrice times further one two three four five""".split())
_NUMBERS = {"once": 1, "twice": 2, "thrice": 3, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}

_LIST = re.compile(r"^(?:list|show)(?: all| open)? windows$")
_CYCLE = re.compile(r"^(?:(next|previous|last|other) window|switch(?: the)? windows?)$")
_SWITCH = re.compile(r"^(?:switch|go|change|alt tab)(?: back)? to (.+)$|^(?:focus|activate)(?: on)? (.+)$")
_MINIMIZE = re.compile(r"^minimi[sz]e\b(.*)$")
_SPLIT = re.compile(r"^split\b(.*)$")
_PLACE = re.compile(r"^(snap|tile|dock|move|put|place|resize|make|maximi[sz]e|full ?screen)\b(.*)$")
_BARE_PLACE = re.compile(r"^(?:window )?(?:left|right|top|bottom|upper|lower|full|half|quarter)\b")
_FRACTIONS = (
    ("three-quarter", re.compile(r"\b(?:3/4|three[ -]?(?:quarters?|fourths?))(?![\w/])")),
    ("full", re.compile(r"\b(?:4/4|full(?:[ -]?screen)?|whole|maximi[sz]ed?)(?![\w/])")),
    ("half", re.compile(r"\b(?:1/2|2/4|half)(?![\w/])")),
    ("quarter", re.compile(r"\b(?:1/4|quarter|fourth|corner)(?![\w/])")),
)
_PLACE_FILLER = frozenset("""the a to on in at of side screen window app application it this current
active and half quarter corner please snap tile dock move put place resize make""".split())
_CURRENT = frozenset({"window", "screen", "it", "this", "current", "active"})
# "open wikipedia.org" or "go to wikipedia"; "go to the talk page" is left to the model.
_URL = re.compile(r"^\s*(?:please\s+)?(?:open|visit|go to|browse to)\s+"
                  r"((?:https?://)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?|wikipedia)\s*$", re.IGNORECASE)
_SITES = {"wikipedia": "en.wikipedia.org"}


def _clean(instruction: str) -> str:
    text = re.sub(r"[\"'.!?,]", " ", instruction.lower()).strip()
    return " ".join(re.sub(r"^please ", "", text).split())


def parse_scroll(instruction: str) -> tuple[str, float, str] | None:
    """(direction, amount, name of the element to scroll to), or None."""
    found = _SCROLL.match(instruction)
    if not found:
        return None
    rest = _clean(found.group(1))
    end = re.fullmatch(r"(?:(?:all the way )?to )?(?:the )?(?:very )?(top|bottom|start|end)"
                       r"(?: of (?:the )?page)?|all the way (up|down)", rest)
    if end:
        word = end.group(1) or end.group(2)
        return {"start": "top", "up": "top", "end": "bottom", "down": "bottom"}.get(word, word), 1, ""
    if rest.startswith("to "):
        return "into_view", 1, re.sub(r"^to (?:the )?", "", rest)
    words = rest.split()
    if any(w not in _SCROLL_WORDS and not w.isdigit() for w in words):
        return None
    amount: float = next((int(w) if w.isdigit() else _NUMBERS[w]
                          for w in words if w.isdigit() or w in _NUMBERS), 1)
    if {"bit", "little", "slightly"} & set(words):
        amount = 0.4
    return ("up" if "up" in words else "down"), min(amount, 20), ""


def match_window(name: str, windows: list[Window], titles: bool = True) -> Window | None:
    """The topmost window whose app (or title) contains every word of `name`."""
    words = [w for w in re.findall(r"\w+", name.lower())
             if w not in ("the", "window", "app", "application", "a")]
    if not words:
        return None
    for field in ("app", "title")[: 2 if titles else 1]:
        for window in reversed(windows):
            found = set(re.findall(r"\w+", getattr(window, field).lower()))
            # "text editor" also names org.gnome.TextEditor.
            if all(word in found for word in words) or "".join(words) in found:
                return window
    return None


def parse_layout(text: str) -> tuple[str | None, str]:
    """(layout named in `text`, the words left over, which name the window)."""
    size = None
    for name, pattern in _FRACTIONS:
        if pattern.search(text):
            size, text = name, pattern.sub(" ", text)
            break
    text = text.replace("upper", "top").replace("lower", "bottom").replace("-", " ")
    words = text.split()
    vertical = next((w for w in words if w in ("top", "bottom")), None)
    horizontal = next((w for w in words if w in ("left", "right")), None)
    rest = " ".join(w for w in words
                    if w not in _PLACE_FILLER and w not in ("top", "bottom", "left", "right"))
    side = horizontal or vertical
    if size == "full":
        return FULL, rest
    if vertical and horizontal:
        return (f"{vertical}-{horizontal}" if size in (None, "quarter") else None), rest
    if side is None or size == "quarter":  # a quarter needs a corner
        return None, rest
    return (f"{side}-3/4" if size == "three-quarter" else side), rest


def _done(instruction: str, ok: bool, reason: str, kind: str = "window", **check) -> State:
    """`check` is what the verifier node can look up again afterwards."""
    print(f"  {'PASS' if ok else 'FAIL'}: {reason}")
    state = State(instruction)
    state.ok, state.reason = ok, reason
    state.trace["command"] = {"kind": kind, **check}
    return state


def _scroll(instruction: str, ui: UI, desktop, dry: bool) -> State | None:
    parsed = parse_scroll(instruction)
    if parsed is None:
        return None
    direction, amount, name = parsed
    if desktop and not desktop.wait():
        return _done(instruction, False, "the window to act on is not active", "scroll")
    element = None
    if name:
        elements = list(ui.locator.snapshot().elements)
        scores = _scores(name, elements)
        if not elements or max(scores) <= 0:
            return _done(instruction, False, f'nothing on screen is called "{name}"', "scroll")
        element = elements[scores.index(max(scores))]
    if dry:
        return _done(instruction, False, f"skipped (dry run): scroll {direction}", "scroll")
    result = ui.executor.scroll(element, direction, amount)
    if result.ok:
        return _done(instruction, True, f"scrolled {'to the ' if direction in ('top', 'bottom') else ''}{direction} via {result.method}", "scroll")
    reason = ("nothing moved: already at the end, or nothing here scrolls"
              if result.error == "not_actionable" else result.error)
    return _done(instruction, False, f"scroll failed: {reason}", "scroll")


def _others(desktop, windows: list[Window]) -> list[Window]:
    """Every window but the one the agent is typed into."""
    return [w for w in windows if w.id != desktop.home_window]


def _current(desktop, windows: list[Window]) -> Window | None:
    """The window "this window" means: the target's, else the last one used."""
    others = _others(desktop, windows)
    mine = [w for w in others if w.pid == desktop.target]
    found = mine or others
    return found[-1] if found else None


def _switch(desktop, window: Window) -> None:
    desktop.windows.activate(window)
    desktop.target = window.pid  # later instructions act on this window


def _window(instruction: str, desktop, dry: bool) -> State | None:
    text = _clean(instruction)
    listing, cycle, switch = _LIST.match(text), _CYCLE.match(text), _SWITCH.match(text)
    minimize, split, place = _MINIMIZE.match(text), _SPLIT.match(text), _PLACE.match(text)
    if not (listing or cycle or switch or minimize or split or place or _BARE_PLACE.match(text)):
        return None
    try:
        windows = desktop.windows.list()
        if listing:
            for w in reversed(windows):
                print(f"    {w.app}: {w.title[:80]}")
            return _done(instruction, True, f"{len(windows)} windows")

        if cycle:
            others = _others(desktop, windows)
            if not others:
                return _done(instruction, False, "there is no other window")
            # "previous" goes back to the one just used; "next" goes round all of them.
            if cycle.group(1) == "next":
                window = others[0]
            else:
                window = others[-2] if len(others) > 1 else others[0]
            if not dry:
                _switch(desktop, window)
            return _done(instruction, not dry, f"switched to {window.app}: {window.title[:60]}",
                         focus=window.id)

        if switch:
            name = switch.group(1) or switch.group(2)
            # "switch to dark mode" is about the page, so titles count only for windows.
            window = match_window(name, windows, titles=bool(re.search(r"\b(window|app)\b", name)))
            if window is None:
                return None
            if not dry:
                _switch(desktop, window)
            return _done(instruction, not dry, f"switched to {window.app}: {window.title[:60]}",
                         focus=window.id)

        if split:
            rest = re.sub(r"\b(?:the )?(?:screen|windows?|between|into)\b", " ", split.group(1))
            names = [n.strip() for n in re.split(r"\band\b|\bwith\b|\bvs\b", rest) if n.strip()]
            count = re.fullmatch(r"\s*([234])?(?: ways| parts)?\s*", rest)
            if count:
                chosen = _others(desktop, windows)[::-1][: int(count.group(1) or 2)]
            else:
                chosen = [match_window(n, windows) for n in names]
                if None in chosen:
                    return None
            if len(chosen) not in SPLITS or len(set(chosen)) != len(chosen):
                return _done(instruction, False, "splitting needs 2 to 4 different windows")
            return _place(instruction, desktop, list(zip(chosen, SPLITS[len(chosen)])), dry)

        if minimize:
            rest = parse_layout(minimize.group(1))[1]
            window = match_window(rest, windows) if rest else _current(desktop, windows)
            if window is None:
                return None
            if not dry:
                desktop.windows.minimize(window)
            return _done(instruction, not dry, f"minimized {window.app}")

        verb, body = (place.group(1), place.group(2)) if place else ("", text)
        if verb.startswith(("maximi", "full")):
            body += " full"
        layout, rest = parse_layout(body)
        if layout is None:
            return None
        # "move to the top" is about a list; moving a window has to say so.
        if (verb in ("move", "put", "place", "make", "resize") and not rest
                and not _CURRENT & set(body.split())
                and not any(p.search(body) for _, p in _FRACTIONS)):
            return None
        window = match_window(rest, windows) if rest else _current(desktop, windows)
        if window is None:
            return None
        return _place(instruction, desktop, [(window, layout)], dry)
    except WindowError as exc:
        return _done(instruction, False, str(exc))


def _place(instruction: str, desktop, plan: list[tuple[Window, str]], dry: bool) -> State:
    if dry:
        said = ", ".join(f"{w.app} -> {layout}" for w, layout in plan)
        return _done(instruction, False, f"skipped (dry run): {said}")
    said, ok, rects = [], True, []
    for window, layout in plan:
        wanted, got = desktop.windows.place(window, layout)
        rects.append((window.id, wanted))
        close = all(abs(a - b) <= TOLERANCE_PX for a, b in zip(wanted, got))
        ok = ok and close
        said.append(f"{window.app} -> {layout}" + ("" if close else
                    f" (wanted {wanted[2]}x{wanted[3]}, app allows {got[2]}x{got[3]})"))
    _switch(desktop, plan[0][0])
    return _done(instruction, ok, ", ".join(said), focus=plan[0][0].id, rects=rects)


def is_window_command(instruction: str, desktop) -> bool:
    """Whether this arranges or switches windows, which only the desktop can do."""
    with contextlib.redirect_stdout(io.StringIO()):
        return _window(instruction, desktop, dry=True) is not None


def _open_url(instruction: str, ui: UI, dry: bool) -> State | None:
    found = _URL.match(instruction)
    if not found:
        return None
    url = _SITES.get(found.group(1).lower(), found.group(1))
    if dry:
        return _done(instruction, False, f"skipped (dry run): open {url}", "open_url")
    result = ui.executor.open(url)
    reason = f"opened {url}" if result.ok else f"could not open {url}: {result.error}"
    return _done(instruction, result.ok, reason, "open_url", url=url)


def command(instruction: str, ui: UI, desktop=None, dry: bool = False) -> State | None:
    """Run a direct command. None if the instruction is not one."""
    state = _scroll(instruction, ui, desktop, dry)
    if state is None and desktop:
        state = _window(instruction, desktop, dry) or desktop.open(instruction)
    elif state is None and getattr(ui, "target", None) == "browser":
        state = _open_url(instruction, ui, dry)
    return state

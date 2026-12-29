"""Visible end-to-end run of the UI backend: Locator, Executor and Verifier.

    .venv/bin/python src/ui/backend/test/e2e.py              # browser, then desktop
    .venv/bin/python src/ui/backend/test/e2e.py --only browser
    .venv/bin/python src/ui/backend/test/e2e.py --delay 2    # slower, easier to watch
    .venv/bin/python src/ui/backend/test/e2e.py --no-portal  # skip real keyboard input

It opens its own Chrome window (temporary profile) and its own GTK window, so no
personal data or app is touched. With the portal steps, GNOME asks for permission
to control the keyboard: click "Share"/"Allow". Do not use the computer meanwhile.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve()
sys.path.insert(0, str(SCRIPT.parents[3]))
# PyGObject comes from the system; a venv does not see it by default.
sys.path.append("/usr/lib/python3/dist-packages")

from ui.backend.main import UI  # noqa: E402
from ui.backend.types import Expectation, Query  # noqa: E402
from ui.backend.windows import WindowError, Windows  # noqa: E402

TITLE = "Ostrich E2E"
APP_ID = "dev.ostrich.E2E"

PAGE = """<!doctype html><title>Ostrich E2E</title>
<style>body{font:16px sans-serif;margin:16px;max-width:640px}
#banner{position:fixed;top:0;left:0;right:0;background:#123;color:#fff;padding:8px;z-index:9}
input,select,button{font:inherit;margin:4px}iframe{width:300px;height:60px}</style>
<div id=banner>starting</div><br><br>
<h1>Test page</h1>
<label>Name <input id=name></label><br>
<label>Secret <input type=password value="hunter2"></label><br>
<label><input type=checkbox id=agree> Agree</label><br>
<label><input type=radio name=r> Blue</label><br>
<label>Colour <select id=colour><option>Red</option><option>Green</option></select></label><br>
<button onclick="say('sent ' + name_.value)">Send</button>
<button disabled>Locked</button>
<button id=swap onclick="say('swapped');this.replaceWith(this.cloneNode(true))">Reload me</button>
<p id=out>waiting</p>
<a href="/two">Next page</a><br>
<iframe srcdoc="<button onclick=&quot;this.textContent='Framed done'&quot;>Framed</button>"></iframe>
<div id=host></div>
<div style="height:1500px"></div>
<button onclick="say('bottom clicked')">Bottom button</button>
<script>
const name_ = document.getElementById('name');
const say = t => document.getElementById('out').textContent = t;
document.getElementById('host').attachShadow({mode:'open'}).innerHTML = '<button>Shadow button</button>';
document.getElementById('host').shadowRoot.firstChild.onclick = () => say('shadow clicked');
</script>"""

PAGE_TWO = "<!doctype html><title>Two</title><h1>Second page</h1>"


# --------------------------------------------------------------------------- report


class Report:
    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.passed = 0
        self.failed: list[str] = []
        self.known: list[str] = []
        self.skipped: list[str] = []

    def check(self, name: str, ok: bool, detail: object = "") -> bool:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"  -> {detail}"), flush=True)
        if ok:
            self.passed += 1
        else:
            self.failed.append(f"{name}: {detail}")
        time.sleep(self.delay)
        return ok

    def known_bug(self, name: str, still_broken: bool) -> None:
        print(f"  {'KNOWN BUG' if still_broken else 'FIXED'}  {name}", flush=True)
        if still_broken:
            self.known.append(name)

    def skip(self, name: str, why: str) -> None:
        print(f"  SKIP  {name} ({why})", flush=True)
        self.skipped.append(f"{name}: {why}")

    def summary(self) -> int:
        print(f"\n{self.passed} passed, {len(self.failed)} failed, "
              f"{len(self.known)} known bugs, {len(self.skipped)} skipped")
        for title, items in (("Failed", self.failed), ("Known bugs", self.known), ("Skipped", self.skipped)):
            if items:
                print(f"{title}:")
                for item in items:
                    print(f"  - {item}")
        return 1 if self.failed else 0


def pick(ui: UI, label: str | None = None, role: str | None = None):
    """Take a fresh snapshot (old ids die with it) and return the best candidate."""
    ui.locator.snapshot()
    found = ui.locator.find(Query(label=label, role=role))
    if not found:
        raise LookupError(f"not found: role={role} label={label}")
    return found[0]


def step(report: Report, name: str, run) -> None:
    """A crash in one step is a failure of that step, not of the whole run."""
    try:
        run(name)
    except Exception as exc:
        report.check(name, False, f"{type(exc).__name__}: {exc}")


def acted(report: Report, name: str, result, confirm=lambda: True) -> None:
    if not result.ok:
        report.check(name, False, f"{result.method}: {result.error}")
        return
    time.sleep(0.3)
    report.check(f"{name} [{result.method}]", bool(confirm()), "action reported ok but nothing changed")


# --------------------------------------------------------------------------- browser


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = (PAGE_TWO if self.path == "/two" else PAGE).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


def browser_run(report: Report) -> None:
    print("\n== BROWSER ==")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    with tempfile.TemporaryDirectory() as profile:
        ui = UI("browser", profile_dir=profile)
        try:
            browser_steps(report, ui, url)
        finally:
            ui.close()
            server.shutdown()


def browser_steps(report: Report, ui: UI, url: str) -> None:
    ex, verify = ui.executor, ui.verifier.verify

    def page():
        return ui.locator.page

    def out() -> str:
        return page().inner_text("#out")

    def target(name: str, label: str, role: str | None = None):
        """Find an element, then outline it and name the step on the page."""
        page().evaluate("t => { const b = document.getElementById('banner'); if (b) b.textContent = t }", name)
        candidate = pick(ui, label, role)
        ui.locator.resolve(candidate.element.id).evaluate(
            "e => { e.scrollIntoView({block: 'center'}); e.style.outline = '4px solid red' }")
        time.sleep(report.delay)
        return candidate

    def open_page(n):
        acted(report, n, ex.open(url), lambda: page().title() == TITLE)

    def read(n):
        snap = ui.locator.snapshot()
        names = {e.name for e in snap.elements}
        wanted = {"Name", "Agree", "Send", "Next page", "Framed", "Shadow button", "Bottom button"}
        report.check(n, wanted <= names, f"missing {wanted - names}")

    def password(n):
        snap = ui.locator.snapshot()
        secret = [e for e in snap.elements if "protected" in e.states]
        report.check(n, len(secret) == 1 and secret[0].value is None
                     and "hunter2" not in repr(snap), secret)

    def type_text(n):
        el = target(n, "Name", "textbox").element
        acted(report, n, ex.type(el, "Asha"), lambda: page().input_value("#name") == "Asha")

    def append(n):
        el = target(n, "Name", "textbox").element
        acted(report, n, ex.type(el, " R", clear=False), lambda: page().input_value("#name") == "Asha R")
        report.check("verify value",
                     verify(Expectation(query=Query(label="Name", role="textbox"), value="Asha R")).ok)

    def click(n):
        el = target(n, "Send", "button").element
        before = ui.locator.snapshot()
        el = pick(ui, "Send", "button").element
        acted(report, n, ex.click(el), lambda: out() == "sent Asha R")
        report.check("verify snapshot changed",
                     verify(Expectation(snapshot_changed=True, previous_hash=before.hash)).ok)

    def checkbox(n):
        el = target(n, "Agree", "checkbox").element
        acted(report, n, ex.click(el), lambda: page().is_checked("#agree"))
        query = Query(label="Agree", role="checkbox")
        report.check("verify checked", verify(Expectation(query=query, state="checked")).ok)
        report.check("verify rejects wrong state",
                     not verify(Expectation(query=query, state="!checked", timeout_ms=300)).ok)

    def radio(n):
        el = target(n, "Blue", "radio").element
        acted(report, n, ex.click(el), lambda: page().is_checked("input[type=radio]"))

    def select(n):
        el = target(n, "Colour", "combobox").element
        acted(report, n, ex.select(el, "Green"), lambda: page().input_value("#colour") == "Green")

    def disabled(n):
        el = target(n, "Locked", "button").element
        result = ex.click(el)
        report.check(n, result.error == "not_actionable", result)

    def stale(n):
        first = target(n, "Reload me", "button")
        ex.click(first.element)
        result = ex.click(first.element)
        report.check(f"{n}: old handle is stale", result.error == "stale", result)
        healed = ui.locator.heal(first.fingerprint, Query(label="Reload me", role="button"))
        report.check(f"{n}: heal finds it again",
                     bool(healed) and healed[0].heal_level >= 0, healed[:1])
        report.check(f"{n}: healed element clicks", ex.click(healed[0].element).ok)

    def shadow(n):
        el = target(n, "Shadow button").element
        acted(report, n, ex.click(el), lambda: out() == "shadow clicked")

    def framed(n):
        el = target(n, "Framed", "button").element
        acted(report, n, ex.click(el), lambda: page().frames[1].inner_text("button") == "Framed done")

    def scrolling(n):
        page().evaluate("() => scrollTo(0, 0)")
        time.sleep(0.5)
        el = pick(ui, "Bottom button", "button").element
        report.check("bottom button starts off screen", not el.in_view, el.bbox)
        acted(report, "scroll into view", ex.scroll(el, "into_view"), lambda: page().evaluate("scrollY") > 500)
        here = page().evaluate("scrollY")
        acted(report, "scroll up", ex.scroll(direction="up", amount=2),
              lambda: page().evaluate("scrollY") < here)

    def keys(n):
        el = target(n, "Name", "textbox").element
        ex.type(el, "")
        page().focus("#name")
        ex.type(el, "old text", clear=True)
        page().focus("#name")
        ex.press("ctrl+a")
        acted(report, n, ex.press("z"), lambda: page().input_value("#name") == "z")
        ex.press("shift+a")
        report.known_bug("shift+letter types a lowercase letter in the browser",
                         page().input_value("#name") == "za")

    def navigate(n):
        el = target(n, "Next page", "link").element
        acted(report, n, ex.click(el), lambda: page().url.endswith("/two"))
        acted(report, "press alt+left goes back", ex.press("alt+left"), lambda: page().url == url)

    def local_files(n):
        result = ex.open("file:///etc/passwd")
        report.check(n, result.error == "unsupported", result)

    for name, run in (
        ("open page", open_page), ("snapshot sees page, iframe and shadow DOM", read),
        ("password is never read", password), ("type into textbox", type_text),
        ("type without clearing", append), ("click button", click), ("tick checkbox", checkbox),
        ("choose radio", radio), ("select option", select), ("disabled button refused", disabled),
        ("stale element", stale), ("click inside shadow DOM", shadow), ("click inside iframe", framed),
        ("scrolling", scrolling), ("press keys", keys), ("follow link", navigate),
        ("local files refused", local_files),
    ):
        step(report, name, run)

    step(report, "known: verifier role", lambda n: report.known_bug(
        "verifier accepts a link when a button is expected",
        verify(Expectation(query=Query(role="button", label="Next page"), timeout_ms=300)).ok))

    def heal_bug(n):
        fp = pick(ui, "Send", "button").fingerprint
        page().evaluate("() => document.body.innerHTML = '<p>gone</p>'")
        try:
            ui.locator.heal(fp, Query(description="nothing like this"))
            report.known_bug("heal crashes on a description-only query", False)
        except ValueError:
            report.known_bug("heal crashes on a description-only query", True)

    step(report, "known: heal", heal_bug)


# --------------------------------------------------------------------------- desktop


def gtk_app(parent: int) -> None:
    """The window under test. Runs as its own process, under the system Python."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk

    def activate(app) -> None:
        window = Gtk.ApplicationWindow(application=app, title=TITLE, default_width=480, default_height=520)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        status = Gtk.Label(label="waiting")

        entry = Gtk.Entry(placeholder_text="Name")
        entry.update_property([Gtk.AccessibleProperty.LABEL], ["Name"])
        secret = Gtk.PasswordEntry()
        secret.set_text("hunter2")
        check = Gtk.CheckButton(label="Agree")
        send = Gtk.Button(label="_Send", use_underline=True)
        send.connect("clicked", lambda *_: status.set_label(f"sent {entry.get_text()}"))
        locked = Gtk.Button(label="Locked", sensitive=False)

        colours = Gtk.ListBox()
        for colour in ("Red", "Green"):
            row = Gtk.ListBoxRow(child=Gtk.Label(label=colour))
            row.update_property([Gtk.AccessibleProperty.LABEL], [colour])
            colours.append(row)

        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for n in range(1, 31):
            rows.append(Gtk.Button(label=f"Row {n}"))
        scroller = Gtk.ScrolledWindow(child=rows, vexpand=True, min_content_height=120)

        close = Gtk.Button(label="Close window")
        close.connect("clicked", lambda *_: window.close())

        for widget in (status, entry, secret, check, send, locked, colours, scroller, close):
            box.append(widget)
        window.set_child(box)
        window.present()

    def watch_parent() -> bool:
        if os.getppid() != parent and not Path(f"/proc/{parent}").exists():
            app.quit()  # never leave the window behind if the test dies
        return True

    app = Gtk.Application(application_id=APP_ID)
    app.connect("activate", activate)
    GLib.timeout_add_seconds(2, watch_parent)
    app.run([])


def is_ours(ui: UI) -> bool:
    snap = ui.locator.snapshot()
    return any(e.name == TITLE for e in snap.elements)


def switch_to_ours() -> None:
    try:
        windows = Windows()
        for window in windows.list():
            if window.title == TITLE:
                windows.activate(window)
    except WindowError:
        pass  # the person running the test clicks it instead


def linux_run(report: Report, use_portal: bool) -> None:
    print("\n== DESKTOP ==")
    apps = Path.home() / ".local" / "share" / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    entry = apps / f"{APP_ID}.desktop"
    # A temporary launcher entry, so that executor.open() itself starts the window.
    entry.write_text(
        "[Desktop Entry]\nType=Application\n"
        f"Name={TITLE}\nNoDisplay=false\n"
        f"Exec=/usr/bin/python3 \"{SCRIPT}\" --app {os.getpid()}\n"
    )
    ui = UI("linux")
    try:
        time.sleep(1)
        linux_steps(report, ui, use_portal)
    finally:
        entry.unlink(missing_ok=True)


def linux_steps(report: Report, ui: UI, use_portal: bool) -> None:
    ex, verify = ui.executor, ui.verifier.verify

    opened = ex.open(TITLE)
    if not report.check("open app", opened.ok, opened):
        return
    for attempt in range(60):
        if is_ours(ui):
            break
        if attempt == 4:  # GNOME often opens it behind the terminal
            switch_to_ours()
        if attempt == 8:
            print(f"  >>> Click the '{TITLE}' window to give it focus.", flush=True)
        time.sleep(0.5)
    if not report.check("test window is active", is_ours(ui), ui.locator.snapshot().reason):
        return

    def element(label: str | None, role: str | None = None):
        # Never act on another window: stop if focus has moved.
        if not is_ours(ui):
            raise RuntimeError("test window lost focus")
        return pick(ui, label, role).element

    def shows(text: str) -> bool:
        return any(e.name == text for e in ui.locator.snapshot().elements)

    def has_state(label: str, role: str, state: str) -> bool:
        return verify(Expectation(query=Query(label=label, role=role), state=state)).ok

    def read(n):
        names = {e.name_norm for e in ui.locator.snapshot().elements}
        wanted = {"Name", "Agree", "Send", "Locked", "Close window", "waiting"}
        report.check(n, wanted <= names, f"missing {wanted - names}; saw {sorted(names)}")

    def password(n):
        snap = ui.locator.snapshot()
        report.check(n, "hunter2" not in repr(snap) and any("protected" in e.states for e in snap.elements),
                     [e for e in snap.elements if e.role == "textbox"])

    def type_text(n):
        acted(report, n, ex.type(element("Name", "textbox"), "Asha"),
              lambda: any(e.value == "Asha" for e in ui.locator.snapshot().elements))

    def append(n):
        acted(report, n, ex.type(element("Name", "textbox"), " R", clear=False),
              lambda: any(e.value == "Asha R" for e in ui.locator.snapshot().elements))

    def click(n):
        before = ui.locator.snapshot()
        acted(report, n, ex.click(element("Send", "button")), lambda: shows("sent Asha R"))
        report.check("verify snapshot changed",
                     verify(Expectation(snapshot_changed=True, previous_hash=before.hash)).ok)

    def checkbox(n):
        acted(report, n, ex.click(element("Agree", "checkbox")),
              lambda: has_state("Agree", "checkbox", "checked"))

    def disabled(n):
        result = ex.click(element("Locked", "button"))
        report.check(n, result.error == "not_actionable", result)

    def select(n):
        lists = [e for e in ui.locator.snapshot().elements if e.name_norm in ("Red", "Green")]
        parent = next((c for c in ui.locator.snapshot().elements
                       if "LIST" in str(ui.locator.resolve(c.id).get_role()).upper()
                       and "ITEM" not in str(ui.locator.resolve(c.id).get_role()).upper()), None)
        if parent is None:
            report.check(n, False, f"list not found; options seen: {[e.name for e in lists]}")
            return
        acted(report, n, ex.select(parent, "Green"),
              lambda: any(e.name_norm == "Green" and "selected" in e.states
                          for e in ui.locator.snapshot().elements))

    def heal(n):
        ui.locator.snapshot()
        query = Query(label="Send", role="button")
        first = ui.locator.find(query)[0]
        ui.locator.snapshot()
        result = ex.click(first.element)
        report.check(f"{n}: old id is stale", result.error == "stale", result)
        healed = ui.locator.heal(first.fingerprint, query)
        report.check(f"{n}: heal finds it again", bool(healed) and healed[0].heal_level >= 0, healed[:1])

    def into_view(n):
        el = element("Row 30", "button")
        acted(report, n, ex.scroll(el, "into_view"), lambda: pick(ui, "Row 30", "button").element.in_view)

    def keyboard(n):
        el = element("Name", "textbox")
        ui.locator.resolve(el.id).get_component_iface().grab_focus()
        time.sleep(0.5)
        element(None, "textbox")  # raises if focus left our window
        result = ex.press("ctrl+a")
        if not result.ok:
            report.check(n, False, result)
            return
        element(None, "textbox")
        acted(report, n, ex.press("z"),
              lambda: any(e.value == "z" for e in ui.locator.snapshot().elements))

    def native_scroll(n):
        def top() -> float:
            return pick(ui, "Row 30", "button").element.bbox[1]

        element(None, "button")
        before = top()
        acted(report, n, ex.scroll(direction="up", amount=5), lambda: top() != before)

    def close(n):
        acted(report, n, ex.click(element("Close window", "button")),
              lambda: time.sleep(1) or not is_ours(ui))

    steps = [
        ("snapshot sees the window", read), ("password is never read", password),
        ("type into entry", type_text), ("type without clearing", append),
        ("click button", click), ("disabled button refused", disabled),
        ("select list item", select), ("stale element", heal), ("scroll into view", into_view),
        ("native scroll", native_scroll),
    ]
    if use_portal:
        steps += [("press keys through portal", keyboard), ("tick checkbox", checkbox)]
    else:
        report.skip("press keys and tick checkbox", "--no-portal")
    steps.append(("close window", close))
    for name, run in steps:
        step(report, name, run)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", choices=("browser", "linux"))
    parser.add_argument("--delay", type=float, default=0.8, help="seconds to pause between steps")
    parser.add_argument("--no-portal", action="store_true", help="skip real keyboard input")
    parser.add_argument("--app", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.app:
        gtk_app(args.app)
        return 0

    report = Report(args.delay)
    if args.only != "linux":
        step(report, "browser run", lambda _: browser_run(report))
    if args.only != "browser":
        step(report, "desktop run", lambda _: linux_run(report, not args.no_portal))
    return report.summary()


if __name__ == "__main__":
    raise SystemExit(main())

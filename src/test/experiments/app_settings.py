"""Experiment 2: natural-language micro operations on GNOME Settings.

    .venv/bin/python src/test/experiments/app_settings.py

Do not use the computer while it runs. The guard lets the agent press only the
search, main menu and close buttons and type into a search box, so no system
setting can be changed, whatever the agent picks.
"""

from __future__ import annotations

import time
from pathlib import Path

from harness import Guard, Trial, load_model, row, run_trial, write_results

from ui.agent.workflow import Desktop
from ui.backend.main import UI

_SAFE_CLICKS = {"Search", "Main Menu", "Close"}


def is_settings(pid: int | None) -> bool:
    try:
        return Path(f"/proc/{pid}/comm").read_text().startswith("gnome-control")
    except OSError:
        return False


def main() -> None:
    model = load_model(desktop=True)
    ui = UI("linux")

    def allowed(action, el) -> bool:
        if not is_settings(ui.locator.active_pid()):
            return False
        if action == "type":
            return "search" in f"{el.name_norm} {el.description}".lower() or not el.name_norm
        return action == "click" and el.role == "button" and el.name_norm in _SAFE_CLICKS

    ui.executor = Guard(ui.executor, allowed)

    def shows(*names: str) -> bool:
        seen = {e.name_norm for e in ui.locator.snapshot().elements}
        return any(name in seen for name in names)

    def typed(text: str) -> bool:
        return any(e.value == text for e in ui.locator.snapshot().elements)

    desktop = Desktop(ui)
    started = time.monotonic()
    opened = desktop.open("open Settings")
    ok = opened is not None and opened.ok and is_settings(desktop.target)
    rows = [row(1, "open Settings", "Settings window is active", "(app launcher)", "-", "open",
                "PASS" if opened and opened.ok else "FAIL", "PASS" if ok else "FAIL",
                time.monotonic() - started)]
    trials = [
        Trial("click the search button", "a search box appears",
              lambda: any(e.role == "textbox" for e in ui.locator.snapshot().elements)),
        Trial('type "about" in the search box', "box contains about",
              lambda: typed("about")),
        Trial("open the About page", "device details are shown",
              lambda: shows("Device Name", "Hardware Model")),
        Trial("go to the Appearance settings", "style choices are shown",
              lambda: shows("Accent Color", "Style", "Dock")),
        Trial("open the main menu", "menu entries appear",
              lambda: any(e.role == "menuitem" for e in ui.locator.snapshot().elements)),
        Trial("close the window", "Settings is no longer active",
              lambda: not is_settings(ui.locator.active_pid())),
    ]
    for number, trial in enumerate(trials, 2):
        if not ok or not desktop.wait():
            print("Settings is not the active window; stopping.")
            break
        time.sleep(1)
        rows.append(run_trial(number, trial, ui, model))
    write_results("settings", "Experiment 2: desktop app (GNOME Settings)", [
        "Target: GNOME Settings 46.7 through AT-SPI",
        "Guard: only the Search, Main Menu and Close buttons and search typing are allowed",
        "One attempt per instruction, run in order on the same window",
    ], rows)


if __name__ == "__main__":
    main()

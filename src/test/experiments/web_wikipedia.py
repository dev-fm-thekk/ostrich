"""Experiment 1: natural-language micro operations on Wikipedia.

    .venv/bin/python src/test/experiments/web_wikipedia.py [--headless]

Uses a temporary browser profile: not logged in, nothing is edited.
"""

from __future__ import annotations

import re
import sys
import tempfile

from harness import Guard, Trial, load_model, run_trial, write_results

from ui.backend.main import UI

_RISKY = re.compile(r"log ?in|sign ?up|create account|donate|edit|publish|save|upload", re.I)


def main() -> None:
    headless = "--headless" in sys.argv
    model = load_model()
    with tempfile.TemporaryDirectory() as profile:
        ui = UI("browser", profile_dir=profile, headless=headless)
        ui.executor = Guard(ui.executor, lambda action, el: not _RISKY.search(el.name_norm))
        try:
            opened = ui.executor.open("https://en.wikipedia.org/wiki/Main_Page")
            if not opened.ok:
                raise SystemExit(f"could not open Wikipedia: {opened.error}")
            page = lambda: ui.locator.page
            trials = [
                Trial("switch to the dark colour theme", "page turns dark",
                      lambda: "clientpref-night" in page().locator("html").get_attribute("class")),
                Trial('type "Ostrich" in the search box', "box contains Ostrich",
                      lambda: any(i.input_value() == "Ostrich"
                                  for i in page().locator("input[name=search]").all())),
                Trial("press the search button", "Ostrich article opens",
                      lambda: page().url.split("?")[0].endswith("/wiki/Ostrich")),
                Trial("show me who changed this article before", "history page opens",
                      lambda: "action=history" in page().url),
                Trial("go to the discussion page", "Talk page opens",
                      lambda: "Talk:" in page().url),
                Trial("take me back to the front page", "Main Page opens",
                      lambda: page().url.endswith("/wiki/Main_Page")),
            ]
            rows = [run_trial(n, t, ui, model) for n, t in enumerate(trials, 1)]
        finally:
            ui.close()
    # The layout depends on the window width, so each mode keeps its own table.
    write_results("wikipedia-headless" if headless else "wikipedia",
                  "Experiment 1: website (en.wikipedia.org)" + (", wide layout" if headless else ""), [
        f"Target: Chrome, temporary profile, {'headless' if headless else 'visible window'}",
        "Guard: log in, create account, donate, edit, publish, save and upload are blocked",
        "One attempt per instruction, run in order on the same tab",
    ], rows)


if __name__ == "__main__":
    main()

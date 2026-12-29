"""Routing and the common interface, with fakes. No model, screen or browser needed."""

from types import SimpleNamespace

import pytest

from ui.agent.agent import Agent
from ui.agent.router import route
from ui.agent.workflow import Desktop
from ui.backend.types import ActionResult, VerifyResult
from ui.backend.windows import Window


class Model:
    def __init__(self, choice, p):
        self.choice, self.p = choice, p

    def predict(self, state, questions):
        return {"answers": {"route": {"choice": self.choice, "probabilities": {self.choice: self.p}}}}


def test_a_sure_answer_switches_sides():
    chosen = route("open Calculator", Model("desktop", 0.9), current="browser")
    assert (chosen.target, chosen.source) == ("desktop", "laya")


def test_an_unsure_answer_is_still_used_when_a_place_is_named():
    chosen = route('type "Ostrich" in the Wikipedia search box', Model("browser", 0.52), "desktop")
    assert (chosen.target, chosen.source) == ("browser", "laya")


@pytest.mark.parametrize("text", ["scroll down", "scroll to the bottom", "page up"])
def test_a_scroll_that_names_no_place_stays_on_the_current_side(text):
    chosen = route(text, Model("browser", 0.99), current="desktop")
    assert (chosen.target, chosen.source) == ("desktop", "current")


@pytest.mark.parametrize("text", ["scroll down on Wikipedia", "scroll to the top on Wikipedia"])
def test_a_scroll_that_names_a_place_is_routed_by_laya(text):
    assert route(text, Model("browser", 0.6), current="desktop").source == "laya"


def test_the_first_instruction_is_always_asked():
    assert route("scroll down", Model("desktop", 0.55)).source == "laya"


class Windows:
    def __init__(self):
        self.windows = [Window(1, "org.gnome.Settings", "Settings", 20),
                        Window(2, "google-chrome", "Wikipedia", 30)]

    def list(self):
        return self.windows


def fake_ui(target):
    snapshots = iter(range(100))
    return SimpleNamespace(
        target=target,
        locator=SimpleNamespace(snapshot=lambda: SimpleNamespace(hash=next(snapshots), elements=())),
        executor=SimpleNamespace(scroll=lambda *a: ActionResult(True, "fake")),
        verifier=SimpleNamespace(verify=lambda e: VerifyResult(True, "snapshot changed")),
        close=lambda: None,
    )


def agent(model):
    desktop = SimpleNamespace(ui=fake_ui("linux"), windows=Windows(), home_window=None,
                              target=None, exclude=set(), wait=lambda: True,
                              open=lambda instruction: None)
    return Agent(model, browser=fake_ui("browser"), desktop=desktop, headless=True)


def test_scroll_goes_through_the_chosen_adapter_and_is_verified():
    done = agent(Model("browser", 0.9)).run("scroll down on Wikipedia")
    assert done.ok and done.route.target == "browser"
    assert done.state.trace["verifier"]["ran"]
    assert {"route", "switch", "observe", "execute", "verify", "total"} <= set(done.timings_ms)


def test_naming_an_app_selects_its_window():
    subject = agent(Model("desktop", 0.9))
    assert subject.run("scroll down in Settings").ok
    assert subject.desktop.target == 20


def test_window_commands_are_desktop_whatever_the_model_says():
    subject = agent(Model("browser", 0.99))
    assert subject._route("split Settings and Chrome").source == "window"
    assert subject._route("click the search button").source == "laya"


def test_a_crash_is_a_failed_result_not_an_exception():
    subject = agent(Model("browser", 0.9))

    def broken(*args):
        raise RuntimeError("page closed")

    subject._browser.executor.scroll = broken
    done = subject.run("scroll down")
    assert not done.ok and done.state.reason == "crash: RuntimeError: page closed"
    assert subject.current is None


def test_open_waits_until_accessibility_reports_the_new_window(monkeypatch):
    monkeypatch.setattr("ui.agent.workflow.time.sleep", lambda s: None)
    # Settings before the launch, then nothing and the terminal, then Calculator.
    pids = iter([20, None, 1, None, 50])
    desktop = Desktop.__new__(Desktop)
    desktop.ui = SimpleNamespace(
        locator=SimpleNamespace(active_pid=lambda: next(pids)),
        executor=SimpleNamespace(open=lambda name: ActionResult(True, "fake")))
    desktop.home, desktop.target, desktop.exclude = 1, 20, set()
    desktop.windows = SimpleNamespace(
        list=lambda: [Window(9, "org.gnome.Calculator", "Calculator", 50)],
        activate=lambda window: None)
    assert desktop.open("open Calculator").ok
    assert desktop.target == 50

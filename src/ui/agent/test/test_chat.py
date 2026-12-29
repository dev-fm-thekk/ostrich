"""The chat on top of the routed agent, with fakes. No model, screen or browser needed."""

import io
import json
from types import SimpleNamespace

from ui.agent.chat import Chat, Confirmed
from ui.backend.types import ActionResult, Element, VerifyResult

BUTTON = Element("e1", "button", "Go", name_norm="go", actions=frozenset({"click"}),
                 states=frozenset({"enabled"}))


def fake_ui(target, done):
    hashes = iter(range(100))
    return SimpleNamespace(
        target=target,
        locator=SimpleNamespace(
            snapshot=lambda: SimpleNamespace(hash=next(hashes), elements=(BUTTON,), reason=None)),
        executor=SimpleNamespace(click=lambda el: done.append(el) or ActionResult(True, "fake"),
                                 scroll=lambda *a: ActionResult(True, "fake")),
        verifier=SimpleNamespace(verify=lambda e: VerifyResult(True, "snapshot changed")),
        close=lambda: None,
    )


def chat():
    model = SimpleNamespace(predict=lambda s, q: {
        "answers": {"route": {"choice": "browser", "probabilities": {"browser": 0.9}}}})
    desktop = SimpleNamespace(ui=fake_ui("linux", []), windows=SimpleNamespace(list=list),
                              target=None, exclude=set(), wait=lambda: True)
    return Chat(model, io.StringIO(), desktop=desktop, browser=fake_ui("browser", []),
                headless=True)


def test_a_command_is_routed_reported_and_logged(capsys):
    subject = chat()
    subject.instruction("scroll down on Wikipedia")
    out = capsys.readouterr().out
    assert "ROUTE browser (laya, Laya: browser 0.90)" in out and "PASS: snapshot changed" in out
    entry = json.loads(subject.log.getvalue())
    assert entry["target"] == "browser" and "total" in entry["timings_ms"]


def test_actions_are_confirmed_before_they_run(monkeypatch):
    subject, done = chat(), []
    wrapped = Confirmed(fake_ui("browser", done), subject)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    assert wrapped.click(BUTTON).error == "declined" and not done
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    assert wrapped.click(BUTTON).ok and done == [BUTTON]


def test_dry_run_does_not_scroll(capsys):
    subject = chat()
    subject.command("/dry on")
    subject.instruction("scroll down on Wikipedia")
    assert "skipped (dry run)" in capsys.readouterr().out


def test_screen_lists_the_side_that_is_named(capsys):
    chat().command("/screen browser go")
    assert "browser: 1 of 1 elements" in capsys.readouterr().out

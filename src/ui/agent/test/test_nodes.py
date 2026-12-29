"""Intent filtering and shortlisting. No model or screen needed."""

from ui.agent.nodes import MAX_OPTIONS, _evidence, _lines, _shortlist, _supports, intent_of
from ui.backend.types import Element


def element(name, role="link", actions=("click",)):
    return Element(id=name, role=role, name=name, name_norm=name,
                   states=frozenset({"enabled"}), actions=frozenset(actions))


def test_intent_follows_the_wording():
    assert intent_of('type "Ostrich" in the search box') == "type"
    assert intent_of('choose "Japan" as the country') == "select"
    assert intent_of('click "More information"') == "click"
    assert intent_of("enter the settings") == "click"
    assert intent_of('the name is "Asha"') is None


def test_typing_is_only_offered_text_fields():
    assert not _supports(element("Ostrich"), "type")
    assert _supports(element("", "textbox", ("click", "type")), "type")


def test_filler_words_do_not_push_out_the_wanted_element():
    links = [element(f"the history of the town {n} to the east") for n in range(30)]
    dark = element("Dark", "radio", ("click", "toggle"))
    assert dark in _shortlist("switch to the dark colour theme", links + [dark])
    assert len(_shortlist("switch to the dark colour theme", links + [dark])) == MAX_OPTIONS


def test_background_noise_is_not_evidence_of_a_click():
    before = _lines([element("Wi-Fi", "button"), element("Signal strength 78%", "image")])
    wifi = Element(id="w", role="button", name="Wi-Fi", name_norm="Wi-Fi",
                   states=frozenset({"enabled", "selected"}), actions=frozenset({"click"}))
    noise = [wifi, element("Signal strength 19%", "image")]
    assert _evidence(before, noise) == []
    assert _evidence(before, noise + [element("Wired", "button")])

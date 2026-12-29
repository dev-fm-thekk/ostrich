"""Scrollbar moves on the desktop, against a stand-in scrollbar."""

from types import SimpleNamespace

from ui.backend.executor.linux import LinuxExecutor


class Bar:
    def __init__(self, now):
        self.now = now

    def get_value_iface(self):
        return SimpleNamespace(get_minimum_value=lambda: 0.0, get_maximum_value=lambda: 1000.0,
                               get_current_value=lambda: self.now,
                               set_current_value=lambda v: setattr(self, "now", v))

    def get_component_iface(self):
        return SimpleNamespace(get_size=lambda: SimpleNamespace(y=100))


class Keys:
    def __init__(self):
        self.pressed = []

    def press(self, keys):
        self.pressed.append(keys)


def scroll(bar, *args):
    keys = Keys()
    ex = LinuxExecutor(SimpleNamespace(scrollbar=lambda node: bar), portal=keys)
    return ex.scroll(None, *args), keys.pressed


def test_moves_the_scrollbar_without_keys():
    bar = Bar(0.0)
    result, pressed = scroll(bar, "down", 2)
    assert result.ok and result.method == "atspi.value" and bar.now == 160 and not pressed


def test_at_the_end_it_says_so_instead_of_sending_keys():
    result, pressed = scroll(Bar(0.0), "up")
    assert result.error == "not_actionable" and not pressed


def test_without_a_scrollbar_it_uses_page_keys():
    result, pressed = scroll(None, "down", 2)
    assert result.ok and pressed == ["pagedown", "pagedown"]


def row(bbox=(10.0, 20.0, 100.0, 40.0)):
    """A list row as GTK4 shows it: no action, and selecting it opens nothing."""
    node = SimpleNamespace(get_action_iface=lambda: None, get_process_id=lambda: 7,
                           get_parent=lambda: None)
    return node, SimpleNamespace(role="button", bbox=bbox, states={"enabled"},
                                 actions={"click"}, id="row")


class Mouse:
    def __init__(self):
        self.clicks = []

    def start(self):
        pass

    def click(self, *args):
        self.clicks.append(args)


def click(node, el, frame=(7, (960, 0, 960, 1080))):
    mouse = Mouse()
    locator = SimpleNamespace(resolve=lambda i: node, focused_frame=lambda: frame)
    return LinuxExecutor(locator, portal=mouse).click(el), mouse.clicks


def test_a_row_without_an_action_is_clicked_where_its_window_is():
    result, clicks = click(*row())
    assert result.ok and result.method == "portal.pointer"
    assert clicks == [(1020.0, 40.0, "left", 1)]


def test_the_pointer_never_clicks_another_app(monkeypatch):
    monkeypatch.setattr("ui.backend.executor.linux.FOCUS_BACK_S", 0)
    result, clicks = click(*row(), frame=(8, (0, 0, 1920, 1080)))
    assert result.error == "not_actionable" and not clicks


def test_an_element_outside_its_window_is_not_clicked():
    result, clicks = click(*row(bbox=(10.0, 2000.0, 100.0, 40.0)))
    assert result.error == "not_actionable" and not clicks

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib
from context import list_windows

def _resolve_window(window_id):
    windows = list_windows()

    res = list(filter(lambda item: item.window_id == window_id, windows))
    if len(res) < 1:
        return None

    win = res[0].atspi_raw['atspi_object']
    return win

def get_ui_tree(window_id, max_depth=100):
    desktop = Atspi.get_desktop(0)

    window = _resolve_window(window_id)
    if not window:
        print("No matching window with id: ", window_id)
        return None
    test = window.get_child_at_index(0)
    return dir(test)
    # for i in range(window.get_child_count()):
    #     element = desktop.get_child_at_index(i)

if __name__ == "__main__":
    windows = list_windows()
    random = windows[0]

    content = get_ui_tree(random.window_id)
    for ctx in content:
        print(ctx)  
    
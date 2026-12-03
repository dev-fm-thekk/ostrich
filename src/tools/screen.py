import re
import shutil
import subprocess

# D-Bus details for the Window Calls extension
DEST = "org.gnome.Shell"
PATH = "/org/gnome/Shell/Extensions/Windows"
IFACE = "org.gnome.Shell.Extensions.Windows"


def _call_gdbus(method, *args):
    """Run one gdbus method call. Returns (success, stdout, stderr)."""
    cmd = [
        "gdbus", "call", "--session",
        "--dest", DEST,
        "--object-path", PATH,
        "--method", f"{IFACE}.{method}",
        *map(str, args),  # subprocess needs strings
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    return res.returncode == 0, res.stdout.strip(), res.stderr.strip()


def _get_screen_size():
    """Return (width, height) of the screen from xrandr."""
    out = subprocess.run(["xrandr", "--current"], capture_output=True, text=True).stdout
    w, h = re.search(r"current (\d+) x (\d+)", out).groups()
    return int(w), int(h)


def _resolve_win_id(win_or_id):
    """Extract window_id if a Window data model instance was provided."""
    if hasattr(win_or_id, "window_id"):
        return win_or_id.window_id
    return win_or_id


def open_app(alias):
    try:
        cmd = [alias] if shutil.which(alias) else ["gtk-launch", alias]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        return proc.returncode == 0, proc.stdout.strip(), proc.stderr.strip()
    except Exception as e:
        return False


def close_window(pid):
    try:
        cmd = ["kill", str(pid)] if str(pid).lstrip("-").isdigit() else ["pkill", str(pid)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        return proc.returncode == 0, proc.stdout.strip(), proc.stderr.strip()
    except Exception as e:
        return False


def maximize_app(win_id):
    """Maximize the window with this id."""
    win_id = _resolve_win_id(win_id)
    ok, _, _ = _call_gdbus("Maximize", win_id)
    return ok


def minimize_app(win_id):
    """Minimize the window with this id."""
    win_id = _resolve_win_id(win_id)
    ok, _, _ = _call_gdbus("Minimize", win_id)
    return ok

def _place(win, x, y, w, h):
    """Unmaximize a window, then move/resize it. Returns True on success."""
    win_id = _resolve_win_id(win)
    # A maximized window can't be resized, so un-maximize first
    _call_gdbus("Unmaximize", win_id)
    ok, _, _ = _call_gdbus("MoveResize", win_id, x, y, w, h)
    return ok

def _split_screen_half(left, right):
    """Split screen into two, each 50%"""
    sw, sh = _get_screen_size()
    half = sw // 2

    ok1 = _place(left, 0, 0, half, sh)
    ok2 = _place(right, half, 0, sw - half, sh)
    return ok1 and ok2


def _split_screen_3(left, top_right, bottom_right):
    """Left: 50% full height, top-right: 25%, bottom-right: 25%"""
    sw, sh = _get_screen_size()
    half_w = sw // 2
    half_h = sh // 2

    ok1 = _place(left, 0, 0, half_w, sh)
    ok2 = _place(top_right, half_w, 0, sw - half_w, half_h)
    ok3 = _place(bottom_right, half_w, half_h, sw - half_w, sh - half_h)
    return ok1 and ok2 and ok3


def _split_screen_4(top_left, top_right, bottom_left, bottom_right):
    """Four quadrants: 25% each"""
    sw, sh = _get_screen_size()
    half_w = sw // 2
    half_h = sh // 2

    ok1 = _place(top_left, 0, 0, half_w, half_h)
    ok2 = _place(top_right, half_w, 0, sw - half_w, half_h)
    ok3 = _place(bottom_left, 0, half_h, half_w, sh - half_h)
    ok4 = _place(bottom_right, half_w, half_h, sw - half_w, sh - half_h)
    return ok1 and ok2 and ok3 and ok4

def split_screen(split_type, windows):
    """
    Put two windows side by side.
    split_type -> 1 - 1/2, 2 - 3/4, 3 - 1/4
    screens -> list<window_id>
    """

    if split_type == 1:
        """Half split Screen"""
        left, right = windows
        res = _split_screen_half(left, right)
        return res
    elif split_type == 2:
        """Three quaters split"""
        left,top_right, bottom_right = windows
        res = _split_screen_3(left,top_right, bottom_right)
        return res
    elif split_type == 3:
        """Quater split"""
        top_left,top_right,bottom_left,bottom_right = windows
        res = _split_screen_4(top_left, top_right, bottom_left, bottom_right)
        return res
    else:
        return False, f"Not a valid split {split_type}"

def activate_window(window_id):
    """Activate window using gdbus method: Activate using window_id"""
    ok = _call_gdbus("Activate", window_id)
    return ok

"""
from context.context import list_windows

if __name__ == "__main__":
    windows = list_windows()
    msg = "".join(list(map(lambda item: f"{item.window_id} {item.name}\n", windows)))
    print(msg)

    choice = int(input("Window id: "))
    print(f"Activating {choice}")
    activate_window(choice)
"""
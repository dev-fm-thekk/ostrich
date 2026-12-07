"""System control tools for audio, display, media, screenshots, and input."""

from __future__ import annotations

import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional, Sequence
import cactus

Direction = Literal["higher", "lower"]

_GDBUS_POWER_DEST = "org.gnome.SettingsDaemon.Power"
_GDBUS_POWER_PATH = "/org/gnome/SettingsDaemon/Power"
_GDBUS_PROPS_IFACE = "org.freedesktop.DBus.Properties"
_GDBUS_SCREEN_IFACE = "org.gnome.SettingsDaemon.Power.Screen"



# Pure helpers
def _clamp(value: int, minimum: int = 0, maximum: int = 100) -> int:
    """Clamp an integer value to the inclusive [minimum, maximum] range."""
    return max(minimum, min(maximum, value))


def _compute_adjusted_level(current: int, direction: str, level: int) -> Optional[int]:
    """Compute a clamped target percentage from a direction and delta.

    Returns None if `direction` is invalid or `level` is negative.
    """
    if level < 0:
        return None
    if direction == "higher":
        return _clamp(current + level)
    if direction == "lower":
        return _clamp(current - level)
    return None


def _parse_first_percentage(output: str) -> Optional[int]:
    """Extract the first integer percentage (e.g. '45%') from command output."""
    match = re.search(r"(\d+)%", output)
    return int(match.group(1)) if match else None


def _parse_gdbus_int(output: str) -> Optional[int]:
    """Extract the integer value from a gdbus Properties.Get response."""
    match = re.search(r"(\d+)", output)
    return int(match.group(1)) if match else None


def _parse_mute_state(output: str) -> Optional[bool]:
    """Parse `pactl get-*-mute` output into True (muted) or False (unmuted)."""
    normalized = output.strip().lower()
    if "mute: yes" in normalized:
        return True
    if "mute: no" in normalized:
        return False
    return None



# Command execution helper
def _run_command(args: Sequence[str]) -> Optional[subprocess.CompletedProcess[str]]:
    """Run an external command without raising on missing binaries or OS errors."""
    try:
        return subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _run_succeeded(args: Sequence[str]) -> bool:
    """Run an external command and return True iff it exited with code 0."""
    result = _run_command(args)
    return result is not None and result.returncode == 0



# Public system tools
@cactus.tool
def set_volume(direction: Direction, level: int) -> bool:
    """Raise or lower the speaker volume by `level` percent.

    `direction` must be `"higher"` (increase) or `"lower"` (reduce).
    """
    if direction not in ("higher", "lower"):
        return False

    current_result = _run_command(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
    if current_result is None or current_result.returncode != 0:
        return False

    current_volume = _parse_first_percentage(current_result.stdout)
    if current_volume is None:
        return False

    target_volume = _compute_adjusted_level(current_volume, direction, level)
    if target_volume is None:
        return False

    return _run_succeeded(
        ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{target_volume}%"]
    )

@cactus.tool
def set_brightness(direction: Direction, level: int) -> bool:
    """Raise or lower the screen brightness by `level` percent.

    `direction` must be `"higher"` (increase) or `"lower"` (reduce).
    Uses GNOME Settings Daemon over D-Bus, falling back to `brightnessctl`.
    """
    if direction not in ("higher", "lower"):
        return False

    get_result = _run_command(
        [
            "gdbus",
            "call",
            "--session",
            "--dest",
            _GDBUS_POWER_DEST,
            "--object-path",
            _GDBUS_POWER_PATH,
            "--method",
            f"{_GDBUS_PROPS_IFACE}.Get",
            _GDBUS_SCREEN_IFACE,
            "Brightness",
        ]
    )

    if get_result is not None and get_result.returncode == 0:
        current_brightness = _parse_gdbus_int(get_result.stdout)
        if current_brightness is None:
            return False

        target_brightness = _compute_adjusted_level(
            current_brightness, direction, level
        )
        if target_brightness is None:
            return False

        set_ok = _run_succeeded(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                _GDBUS_POWER_DEST,
                "--object-path",
                _GDBUS_POWER_PATH,
                "--method",
                f"{_GDBUS_PROPS_IFACE}.Set",
                _GDBUS_SCREEN_IFACE,
                "Brightness",
                f"<int32 {target_brightness}>",
            ]
        )
        if set_ok:
            return True

    # Fallback: adjust brightness via brightnessctl if gdbus is unavailable.
    if level < 0:
        return False
    delta = f"{level}%+" if direction == "higher" else f"{level}%-"
    return _run_succeeded(["brightnessctl", "set", delta])

@cactus.tool
def screen_shot() -> Optional[str]:
    """Capture the full screen and return the saved image path, or None on failure."""
    pictures_dir = Path.home() / "Pictures"
    pictures_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = pictures_dir / f"screenshot_{timestamp}.png"

    if not _run_succeeded(["gnome-screenshot", "-f", str(output_path)]):
        return None

    return str(output_path) if output_path.exists() else None

@cactus.tool
def toggle_microphone() -> bool:
    """Mute or unmute the default microphone and return True if on, False if off."""
    if not _run_succeeded(["pactl", "set-source-mute", "@DEFAULT_SOURCE@", "toggle"]):
        return False

    state_result = _run_command(["pactl", "get-source-mute", "@DEFAULT_SOURCE@"])
    if state_result is None or state_result.returncode != 0:
        return False

    is_muted = _parse_mute_state(state_result.stdout)
    # Return True when the microphone is active (not muted).
    return is_muted is False

@cactus.tool
def refresh_screen() -> bool:
    """Refresh the active window or page by sending F5."""
    # Keycode 63 corresponds to F5 (:1 press, :0 release).
    return _run_succeeded(["ydotool", "key", "63:1", "63:0"])

@cactus.tool
def toggle_mute() -> bool:
    """Toggle the speaker mute state and return True if muted, False if unmuted."""
    if not _run_succeeded(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"]):
        return False

    state_result = _run_command(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
    if state_result is None or state_result.returncode != 0:
        return False

    return _parse_mute_state(state_result.stdout) is True

@cactus.tool
def pause_media() -> bool:
    """Pause or resume the currently playing media."""
    return _run_succeeded(["playerctl", "play-pause"])

@cactus.tool
def play_next() -> bool:
    """Skip to the next track."""
    return _run_succeeded(["playerctl", "next"])

@cactus.tool
def play_previous() -> bool:
    """Go back to the previous track."""
    return _run_succeeded(["playerctl", "previous"])

@cactus.tool
def copy() -> str:
    """Copy the current selection to the clipboard and return the copied text."""
    # Keycodes 29 (Left Ctrl) and 46 (C) simulate Ctrl+C.
    if not _run_succeeded(["ydotool", "key", "29:1", "46:1", "46:0", "29:0"]):
        return ""

    # Allow the active application a brief moment to update the Wayland clipboard.
    time.sleep(0.3)

    paste_result = _run_command(["wl-paste", "--no-newline"])
    if paste_result is None or paste_result.returncode != 0:
        return ""

    return paste_result.stdout

@cactus.tool
def paste() -> bool:
    """Paste the clipboard contents at the cursor position."""
    # Keycodes 29 (Left Ctrl) and 47 (V) simulate Ctrl+V.
    return _run_succeeded(["ydotool", "key", "29:1", "47:1", "47:0", "29:0"])
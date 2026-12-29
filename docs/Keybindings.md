# Push-to-Talk Keybindings on Linux (After Install)

This document explains how Ostrich automatically binds the Push-to-Talk (PTT) hotkey (`KEY_F9` by default) across Linux desktop environments and what to expect after installing or packaging the app.

Implementation: [`src/audio/ptt.py`](../src/audio/ptt.py) · Audio spec: [`docs/Audio.md`](Audio.md)

---

## Why Wayland Requires Multiple Backends

On **Linux Wayland**, unprivileged applications cannot silently read global key press/release events from other windows. Because of that security boundary, no downloaded binary or AppImage can secretly grab keys across every distro without going through a compositor API, portal, or OS permission (`input` group / `udev`).

Ostrich handles this automatically with `ptt_backend="auto"` by trying each sanctioned mechanism in order and falling back gracefully with zero manual config editing.

---

## Auto-Detection Order (`ptt_backend="auto"`)

| Priority | Backend | Where It Applies | Mode | Prompt / Permission | Auto-Cleanup on Exit |
| --- | --- | --- | --- | --- | --- |
| 1 | `hyprland` | Hyprland (0.57+ Lua & legacy `.conf`) | Hold-to-talk | None | Yes (`hl.unbind` / `keyword unbind`) |
| 2 | `sway` | Sway | Hold-to-talk | None | Yes (`unbindsym`) |
| 3 | `evdev` | Any Wayland or X11 desktop | Hold-to-talk | Requires `/dev/input/event*` read access (`input` group or `udev` rule) | Yes (closes fds) |
| 4 | `portal` | GNOME 48+, KDE Plasma 6+, COSMIC, Hyprland, etc. (`xdg-desktop-portal` `GlobalShortcuts`) | Hold-to-talk | One-time OS confirmation dialog on first bind | Yes (`Session.Close`) |
| 5 | `gnome` | Older GNOME Wayland (without `GlobalShortcuts` portal) | **Tap-to-toggle** | None (writes user's `gsettings` custom keybinding) | Yes (removes only `ostrich-ptt`) |
| 6 | `terminal` | Headless / CI / containers / locked-down desktops | Enter to start/stop | None | Yes |

*(A manual `socket` backend is also available if you want to wire your own compositor shortcut directly to `ostrich-ptt`.)*

---

## How Each Backend Works

### 1. Hyprland (`--backend hyprland`)
- Detects `HYPRLAND_INSTANCE_SIGNATURE` and `hyprctl`.
- **Legacy Hyprland (`hyprland.conf`):** runs `hyprctl keyword bind` (press) and `hyprctl keyword bindr` (release) pointing to `ostrich-ptt start|stop <socket>`.
- **Hyprland 0.57+ (Lua config):** `hyprctl keyword bind` prints `unknown request` while still exiting `0`. Ostrich detects that output and automatically falls back to `hyprctl eval` with:
  - Press: `hl.bind("F9", hl.dsp.exec_cmd("..."))`
  - Release: `hl.bind("F9", hl.dsp.exec_cmd("..."), { release = true })`
  - Cleanup: `hl.unbind("F9")` (removes both press and release binds).

### 2. Sway (`--backend sway`)
- Detects `SWAYSOCK` and `swaymsg`.
- Registers `swaymsg bindsym --no-repeat <key> exec <ostrich-ptt start>` and `swaymsg bindsym --release <key> exec <ostrich-ptt stop>`.
- Removes both binds on exit with `swaymsg unbindsym`.

### 3. `evdev` (`--backend evdev`)
- Reads `/dev/input/event*` directly via `python-evdev`.
- Works identically on **every** Wayland compositor and X11 with true hold-to-talk and zero runtime dialogs.
- Only succeeds when the user has read permission on keyboard input devices (e.g., member of the `input` group or a matching `udev` rule).

### 4. XDG Desktop Portal (`--backend portal`)
- Uses `org.freedesktop.portal.GlobalShortcuts` over a persistent pure-Python DBus connection (`jeepney`, zero C dependencies).
- Official cross-desktop Wayland standard for **GNOME 48+**, **KDE Plasma 6+**, **COSMIC**, and newer compositors.
- Supports true press (`Activated`) and release (`Deactivated`) events.
- On GNOME/KDE, the compositor may show a **one-time system confirmation dialog** the first time Ostrich calls `BindShortcuts`. If the user cancels or the portal is unavailable, `auto` mode falls back to `gnome` or `terminal`.

### 5. GNOME Custom Keybinding (`--backend gnome`)
- Fallback for GNOME sessions where the `GlobalShortcuts` portal is missing or denied.
- Uses `gsettings` to register a dedicated entry at:
  ```text
  /org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/ostrich-ptt/
  ```
- Preserves all existing user custom keybindings when adding and removing its entry.
- **Important limitation:** GNOME custom shortcuts only fire on key press (no key-release event), so this mode works as **tap-to-toggle** (press `F9` once to start recording, press `F9` again to stop).

### 6. Unix Socket (`--backend socket`)
- Opens `/tmp/ostrich-audio-ptt.sock` (configurable via `AudioConfig.socket_path`) and listens for signals from the helper CLI:
  ```bash
  ostrich-ptt start  /tmp/ostrich-audio-ptt.sock
  ostrich-ptt stop   /tmp/ostrich-audio-ptt.sock
  ostrich-ptt toggle /tmp/ostrich-audio-ptt.sock
  ```
- Useful if a user prefers binding their own key in any window manager (e.g., i3, Niri, River, GNOME, KDE).

### 7. Terminal (`--backend terminal`)
- Zero-permission fallback: press `Enter` in the terminal to start and stop recording.

---

## Packaging & Post-Install Behavior

`pyproject.toml` exposes two audio entrypoints:
- `ostrich-audio` (`audio.main:main`) — runs the audio pipeline CLI.
- `ostrich-ptt` (`audio.ptt:cli_main`) — lightweight signal sender invoked by compositor/GNOME keybinds.

When building keybind commands, `ptt_command()` prefers `ostrich-ptt` on `PATH` and falls back to `<sys.executable> -m audio.ptt`.

### What Happens After a User Installs Ostrich

| Distribution Format | Keybinding Experience After Install |
| --- | --- |
| **`uv` / `pip` / `pipx` wheel** | `ostrich-ptt` is placed in the venv/bin dir. `HyprlandPTT`, `SwayPTT`, `PortalPTT`, and `GnomePTT` work automatically with no manual config. |
| **`.deb` / `.rpm` / Arch `PKGBUILD`** | Same as above **plus** the package installer can optionally prompt to add the user to the `input` group (or ship a scoped `udev` rule / helper) so `EvdevPTT` works on all desktops with zero runtime dialogs. |
| **AppImage / Standalone Tarball** | Cannot grant itself `/dev/input` permissions. Uses compositor IPC (`Hyprland`/`Sway`), `GlobalShortcuts` portal (one-time OS prompt on GNOME/KDE), or GNOME `gsettings` toggle fallback automatically. Ensure `ostrich-ptt` is on `PATH` or bundled cleanly. |
| **Flatpak** | Runs inside the sandbox, so `GlobalShortcuts` portal (`--backend portal`) is the primary supported mechanism (no host `evdev`, `gsettings`, or compositor sockets unless explicitly granted). |

### Enabling `evdev` (Optional, For Zero-Prompt Hold-to-Talk Everywhere)

```bash
sudo usermod -aG input "$USER"
# Log out and log back in (or reboot) for the group change to take effect.
```

> **Security note:** Membership in the `input` group grants read access to all input devices (including keyboards). Only recommend or enable this opt-in (e.g., as an optional prompt during `.deb`/`.rpm`/Arch install) and keep `portal` / compositor IPC as the default unprivileged path.

---

## CLI Overrides & Examples

```bash
# Auto-detect the best available backend (default)
ostrich-audio

# Pick a specific backend explicitly
ostrich-audio --backend portal
ostrich-audio --backend gnome
ostrich-audio --backend hyprland
ostrich-audio --backend sway
ostrich-audio --backend evdev
ostrich-audio --backend terminal

# Use a different key (evdev key name)
ostrich-audio --key KEY_RIGHTCTRL
```

---

## Troubleshooting

- **Key press doesn't trigger on a laptop:** `F9` may be mapped to a media/brightness key by default. Try `Fn+F9` or pass `--key KEY_RIGHTCTRL`.
- **Hyprland `F9` silently does nothing:** Confirm you are on a build with the `hyprctl eval` Lua fallback in `src/audio/ptt.py` (required for Hyprland 0.57+) and inspect active binds with `hyprctl -j binds`.
- **GNOME toggles instead of hold-to-talk:** You are on the `GnomePTT` (`gsettings`) fallback rather than `PortalPTT`. This happens when `xdg-desktop-portal` `GlobalShortcuts` is missing or the portal confirmation dialog was dismissed.
- **`evdev` skipped in `auto` mode:** Check permissions with `ls -l /dev/input/event*` and `groups` — your user needs `input` group membership or an appropriate `udev` rule.
- **Stale `ostrich-ptt` path after moving/reinstalling:** Restart `ostrich-audio` so it re-registers the keybind with the current `ostrich-ptt` location.

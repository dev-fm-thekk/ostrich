"""Push-to-talk (PTT) trigger backends for Linux (Wayland & X11)."""

import ast
from collections.abc import Callable
import os
import secrets
import selectors
import shlex
import shutil
import socket
import subprocess
import sys
import time
from typing import Any, Protocol

from audio.types import AudioConfig

_EVDEV_TO_KEYSYM: dict[str, str] = {
    "RIGHTCTRL": "Control_R",
    "LEFTCTRL": "Control_L",
    "RIGHTALT": "Alt_R",
    "LEFTALT": "Alt_L",
    "RIGHTSHIFT": "Shift_R",
    "LEFTSHIFT": "Shift_L",
    "SPACE": "space",
    "PAUSE": "Pause",
    "SCROLLLOCK": "Scroll_Lock",
    "CAPSLOCK": "Caps_Lock",
    "INSERT": "Insert",
}

_GNOME_MEDIA_KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
_GNOME_CUSTOM_KEYBINDING_SCHEMA = (
    "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
)
_GNOME_PTT_PATH = (
    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/ostrich-ptt/"
)
_PORTAL_DEST = "org.freedesktop.portal.Desktop"
_PORTAL_PATH = "/org/freedesktop/portal/desktop"
_PORTAL_GS_IFACE = "org.freedesktop.portal.GlobalShortcuts"
_PORTAL_REQ_IFACE = "org.freedesktop.portal.Request"
_PORTAL_SESSION_IFACE = "org.freedesktop.portal.Session"
_PORTAL_SHORTCUT_ID = "ostrich-ptt"


class PTTListener(Protocol):
    """Port for push-to-talk press/release triggers."""

    def wait_press(self) -> float: ...
    def wait_release(self) -> float: ...
    def close(self) -> None: ...


def evdev_key_to_hypr(key_name: str) -> str:
    """Convert an evdev key name like 'KEY_F9' to an XKB/Hyprland/Sway key symbol."""
    stripped = key_name.removeprefix("KEY_")
    return _EVDEV_TO_KEYSYM.get(stripped.upper(), stripped)


def ptt_command(action: str, socket_path: str) -> str:
    """Build a shell command to send a PTT signal, safe for wheel & frozen builds."""
    sock = shlex.quote(socket_path)
    helper = shutil.which("ostrich-ptt")
    if helper:
        return f"{shlex.quote(helper)} {action} {sock}"
    return f"{shlex.quote(sys.executable)} -m audio.ptt {action} {sock}"


def _is_gnome_session() -> bool:
    desktop = (
        f"{os.environ.get('XDG_CURRENT_DESKTOP', '')}:"
        f"{os.environ.get('DESKTOP_SESSION', '')}"
    ).lower()
    return "gnome" in desktop or "ubuntu" in desktop


def _gnome_binding_for_key(key_name: str) -> str:
    """Convert an evdev key name to a GNOME gsettings accelerator string."""
    return evdev_key_to_hypr(key_name)


class TerminalPTT:
    """Zero-permission terminal push-to-talk (press Enter to start/stop)."""

    def __init__(self, prompt_fn: Callable[[str], str] = input) -> None:
        self._prompt = prompt_fn

    def wait_press(self) -> float:
        self._prompt("Press [Enter] to start recording...")
        return time.monotonic()

    def wait_release(self) -> float:
        self._prompt("Recording... press [Enter] to stop.")
        return time.monotonic()

    def close(self) -> None:
        return None


class EvdevPTT:
    """Global hold-to-talk via Linux evdev (/dev/input/event*), works on Wayland & X11."""

    def __init__(self, key_name: str = "KEY_F9") -> None:
        import evdev
        from evdev import ecodes

        if key_name not in ecodes.ecodes:
            raise ValueError(f"Unknown Linux key code: {key_name!r}")

        self._key_code: int = ecodes.ecodes[key_name]
        self._ev_key: int = ecodes.EV_KEY
        self._selector = selectors.DefaultSelector()
        self._devices: list[evdev.InputDevice] = []

        for path in evdev.list_devices():
            try:
                dev = evdev.InputDevice(path)
                caps = dev.capabilities()
                if self._ev_key in caps and self._key_code in caps[self._ev_key]:
                    self._selector.register(dev, selectors.EVENT_READ)
                    self._devices.append(dev)
                else:
                    dev.close()
            except OSError:
                continue

        if not self._devices:
            self.close()
            raise PermissionError(
                "No readable keyboard devices found for evdev. "
                "Add your user to the 'input' group (sudo usermod -aG input $USER) "
                "and re-login, or use ptt_backend='socket' / 'terminal'."
            )

    def _wait_key_value(self, target_value: int) -> float:
        """Wait for key down (1) or key up (0), ignoring auto-repeat (2)."""
        while True:
            for key, _ in self._selector.select():
                dev = key.fileobj
                for event in dev.read():
                    if (
                        event.type == self._ev_key
                        and event.code == self._key_code
                        and event.value == target_value
                    ):
                        return time.monotonic()

    def wait_press(self) -> float:
        return self._wait_key_value(1)

    def wait_release(self) -> float:
        return self._wait_key_value(0)

    def close(self) -> None:
        for dev in self._devices:
            try:
                self._selector.unregister(dev)
            except Exception:
                pass
            try:
                dev.close()
            except Exception:
                pass
        self._devices.clear()
        self._selector.close()


class SocketPTT:
    """Unix-socket PTT listener for compositor binds (e.g. Hyprland bind/bindr)."""

    def __init__(self, socket_path: str = "/tmp/ostrich-audio-ptt.sock") -> None:
        self.socket_path = socket_path
        if os.path.exists(socket_path):
            os.unlink(socket_path)
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(socket_path)
        self._server.listen(4)

    def _wait_signal(self, expected: tuple[str, ...]) -> float:
        while True:
            conn, _ = self._server.accept()
            with conn:
                msg = conn.recv(64).decode("utf-8", errors="ignore").strip().lower()
                if msg in expected:
                    return time.monotonic()

    def wait_press(self) -> float:
        return self._wait_signal(("start", "toggle"))

    def wait_release(self) -> float:
        return self._wait_signal(("stop", "toggle"))

    def close(self) -> None:
        try:
            self._server.close()
        finally:
            if os.path.exists(self.socket_path):
                os.unlink(self.socket_path)


def _lua_quote(value: str) -> str:
    """Return a safely escaped double-quoted Lua string literal."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\0", "\\0")
    )
    return f'"{escaped}"'


class HyprlandPTT(SocketPTT):
    """Automatic runtime hold-to-talk keybind on Hyprland via hyprctl."""

    def __init__(
        self,
        key_name: str = "KEY_F9",
        socket_path: str = "/tmp/ostrich-audio-ptt.sock",
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        super().__init__(socket_path=socket_path)
        self.hypr_key = evdev_key_to_hypr(key_name)
        self._runner = runner
        self._bound = False
        self._use_lua = False

        start_cmd = ptt_command("start", socket_path)
        stop_cmd = ptt_command("stop", socket_path)

        try:
            res = self._hyprctl("keyword", "bind", f", {self.hypr_key}, exec, {start_cmd}")
            if self._is_error_output(res.stdout):
                # Hyprland 0.57+ uses a Lua config API (`hyprctl eval`).
                self._use_lua = True
                key_lua = _lua_quote(self.hypr_key)
                self._eval_ok(
                    f"hl.bind({key_lua}, hl.dsp.exec_cmd({_lua_quote(start_cmd)}))"
                )
                self._eval_ok(
                    f"hl.bind({key_lua}, hl.dsp.exec_cmd({_lua_quote(stop_cmd)}), "
                    "{ release = true })"
                )
            else:
                stop_res = self._hyprctl(
                    "keyword", "bindr", f", {self.hypr_key}, exec, {stop_cmd}"
                )
                if self._is_error_output(stop_res.stdout):
                    raise RuntimeError(
                        f"hyprctl failed to register bindr: {stop_res.stdout.strip()}"
                    )
            self._bound = True
        except Exception:
            self.close()
            raise

    @staticmethod
    def _is_error_output(output: str) -> bool:
        lower = output.strip().lower()
        return lower.startswith(("unknown request", "error:"))

    def _hyprctl(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._runner(
            ["hyprctl", *args],
            check=True,
            capture_output=True,
            text=True,
        )

    def _eval_ok(self, lua_code: str) -> None:
        res = self._hyprctl("eval", lua_code)
        if self._is_error_output(res.stdout):
            raise RuntimeError(f"hyprctl eval failed: {res.stdout.strip()}")

    def close(self) -> None:
        try:
            if self._bound:
                if self._use_lua:
                    cmd = ["hyprctl", "eval", f"hl.unbind({_lua_quote(self.hypr_key)})"]
                else:
                    cmd = ["hyprctl", "keyword", "unbind", f", {self.hypr_key}"]
                self._runner(
                    cmd,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self._bound = False
        finally:
            super().close()


class SwayPTT(SocketPTT):
    """Automatic runtime hold-to-talk keybind on Sway via swaymsg."""

    def __init__(
        self,
        key_name: str = "KEY_F9",
        socket_path: str = "/tmp/ostrich-audio-ptt.sock",
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        super().__init__(socket_path=socket_path)
        self.sway_key = evdev_key_to_hypr(key_name)
        self._runner = runner
        self._bound = False

        start_cmd = ptt_command("start", socket_path)
        stop_cmd = ptt_command("stop", socket_path)
        try:
            self._swaymsg("bindsym", "--no-repeat", self.sway_key, "exec", start_cmd)
            self._swaymsg("bindsym", "--release", self.sway_key, "exec", stop_cmd)
            self._bound = True
        except Exception:
            self.close()
            raise

    def _swaymsg(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._runner(
            ["swaymsg", *args],
            check=True,
            capture_output=True,
            text=True,
        )

    def close(self) -> None:
        try:
            if self._bound:
                for flag in ("--no-repeat", "--release"):
                    self._runner(
                        ["swaymsg", "unbindsym", flag, self.sway_key],
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                self._bound = False
        finally:
            super().close()


class GnomePTT(SocketPTT):
    """Automatic tap-to-toggle custom shortcut for GNOME Wayland via gsettings.

    GNOME custom keybindings only fire on key press (no key-release event), so
    this backend toggles recording on each press and restores the user's
    existing custom-keybindings list cleanly on close().
    """

    is_toggle = True

    def __init__(
        self,
        key_name: str = "KEY_F9",
        socket_path: str = "/tmp/ostrich-audio-ptt.sock",
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        binding_path: str = _GNOME_PTT_PATH,
    ) -> None:
        super().__init__(socket_path=socket_path)
        self.binding = _gnome_binding_for_key(key_name)
        self._runner = runner
        self._binding_path = binding_path
        self._schema_rel = f"{_GNOME_CUSTOM_KEYBINDING_SCHEMA}:{binding_path}"
        self._registered = False

        toggle_cmd = ptt_command("toggle", socket_path)
        try:
            current = self._read_custom_bindings()
            if self._binding_path not in current:
                self._set_custom_bindings([*current, self._binding_path])
            self._gsettings("set", self._schema_rel, "name", "Ostrich Push-to-Talk")
            self._gsettings("set", self._schema_rel, "command", toggle_cmd)
            self._gsettings("set", self._schema_rel, "binding", self.binding)
            self._registered = True
        except Exception:
            self.close()
            raise

    def _gsettings(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._runner(
            ["gsettings", *args],
            check=True,
            capture_output=True,
            text=True,
        )

    def _read_custom_bindings(self) -> list[str]:
        res = self._gsettings("get", _GNOME_MEDIA_KEYS_SCHEMA, "custom-keybindings")
        raw = res.stdout.strip()
        if raw.startswith("@as "):
            return []
        parsed = ast.literal_eval(raw)
        if not isinstance(parsed, list):
            return []
        return [str(item) for item in parsed]

    def _set_custom_bindings(self, paths: list[str]) -> None:
        if not paths:
            self._gsettings(
                "set", _GNOME_MEDIA_KEYS_SCHEMA, "custom-keybindings", "[]"
            )
            return
        formatted = "[" + ", ".join(repr(p) for p in paths) + "]"
        self._gsettings(
            "set", _GNOME_MEDIA_KEYS_SCHEMA, "custom-keybindings", formatted
        )

    def close(self) -> None:
        try:
            if self._registered:
                try:
                    current = self._read_custom_bindings()
                    remaining = [p for p in current if p != self._binding_path]
                    if len(remaining) != len(current):
                        self._set_custom_bindings(remaining)
                except Exception:
                    pass
                for key in ("name", "command", "binding"):
                    self._runner(
                        ["gsettings", "reset", self._schema_rel, key],
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                self._registered = False
        finally:
            super().close()


class PortalPTT:
    """Global hold-to-talk via xdg-desktop-portal GlobalShortcuts (GNOME/KDE/Wayland).

    Uses a persistent pure-Python DBus connection (jeepney). On GNOME/KDE, the
    desktop may show a one-time confirmation dialog the first time the shortcut
    is bound; no manual config editing is required.
    """

    def __init__(
        self,
        key_name: str = "KEY_F9",
        timeout: float = 30.0,
        connection: Any = None,
    ) -> None:
        from jeepney import DBusAddress, HeaderFields, MatchRule, MessageType, new_method_call
        from jeepney.io.blocking import open_dbus_connection

        self._new_method_call = new_method_call
        self._DBusAddress = DBusAddress
        self._HeaderFields = HeaderFields
        self._MatchRule = MatchRule
        self._MessageType = MessageType
        self._conn = (
            connection
            if connection is not None
            else open_dbus_connection(bus="SESSION")
        )
        self._session_handle: str | None = None
        self.trigger = evdev_key_to_hypr(key_name)
        self._shortcut_id = _PORTAL_SHORTCUT_ID

        try:
            bus = DBusAddress(
                "/org/freedesktop/DBus",
                bus_name="org.freedesktop.DBus",
                interface="org.freedesktop.DBus",
            )
            self._portal = DBusAddress(
                _PORTAL_PATH,
                bus_name=_PORTAL_DEST,
                interface=_PORTAL_GS_IFACE,
            )

            sender = self._conn.unique_name.lstrip(":").replace(".", "_")
            self._sender_token = sender

            for iface in (_PORTAL_REQ_IFACE, _PORTAL_GS_IFACE):
                rule = MatchRule(type="signal", interface=iface, sender=_PORTAL_DEST)
                self._call_ok(
                    new_method_call(bus, "AddMatch", "s", (rule.serialise(),))
                )

            req_tok = f"ostrich_cs_{secrets.token_hex(4)}"
            sess_tok = f"ostrich_sess_{secrets.token_hex(4)}"
            code, results = self._call_portal_request(
                "CreateSession",
                "a{sv}",
                (
                    {
                        "handle_token": ("s", req_tok),
                        "session_handle_token": ("s", sess_tok),
                    },
                ),
                req_tok,
                timeout=timeout,
            )
            if code != 0 or "session_handle" not in results:
                raise PermissionError(
                    f"GlobalShortcuts CreateSession rejected (code={code})"
                )
            self._session_handle = self._unwrap_variant(results["session_handle"])

            bind_tok = f"ostrich_bind_{secrets.token_hex(4)}"
            shortcuts = [
                (
                    self._shortcut_id,
                    {
                        "description": ("s", "Ostrich Push-to-Talk"),
                        "preferred_trigger": ("s", self.trigger),
                    },
                )
            ]
            code, _ = self._call_portal_request(
                "BindShortcuts",
                "oa(sa{sv})sa{sv}",
                (
                    self._session_handle,
                    shortcuts,
                    "",
                    {"handle_token": ("s", bind_tok)},
                ),
                bind_tok,
                timeout=timeout,
            )
            if code != 0:
                raise PermissionError(
                    f"GlobalShortcuts BindShortcuts rejected (code={code})"
                )
        except Exception:
            self.close()
            raise

    @staticmethod
    def _unwrap_variant(value: Any) -> Any:
        if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
            return value[1]
        return value

    def _call_ok(self, msg: Any) -> Any:
        reply = self._conn.send_and_get_reply(msg)
        if reply.header.message_type == self._MessageType.error:
            err = reply.header.fields.get(self._HeaderFields.error_name, "DBusError")
            raise RuntimeError(f"{err}: {reply.body}")
        return reply

    def _call_portal_request(
        self,
        method: str,
        signature: str,
        body: tuple[Any, ...],
        req_token: str,
        timeout: float,
    ) -> tuple[int, dict[str, Any]]:
        expected_path = (
            f"/org/freedesktop/portal/desktop/request/{self._sender_token}/{req_token}"
        )
        req_rule = self._MatchRule(
            type="signal",
            interface=_PORTAL_REQ_IFACE,
            member="Response",
            path=expected_path,
            sender=_PORTAL_DEST,
        )
        with self._conn.filter(req_rule) as matches:
            self._call_ok(
                self._new_method_call(self._portal, method, signature, body)
            )
            msg = self._conn.recv_until_filtered(matches, timeout=timeout)
            code, results = msg.body
            return int(code), dict(results)

    def _wait_shortcut_signal(self, member: str) -> float:
        gs_rule = self._MatchRule(
            type="signal",
            interface=_PORTAL_GS_IFACE,
            member=member,
            sender=_PORTAL_DEST,
        )
        with self._conn.filter(gs_rule, bufsize=8) as matches:
            while True:
                msg = self._conn.recv_until_filtered(matches)
                sess, shortcut_id = msg.body[0], msg.body[1]
                if sess == self._session_handle and shortcut_id == self._shortcut_id:
                    return time.monotonic()

    def wait_press(self) -> float:
        return self._wait_shortcut_signal("Activated")

    def wait_release(self) -> float:
        return self._wait_shortcut_signal("Deactivated")

    def close(self) -> None:
        try:
            if self._session_handle is not None:
                try:
                    sess_addr = self._DBusAddress(
                        self._session_handle,
                        bus_name=_PORTAL_DEST,
                        interface=_PORTAL_SESSION_IFACE,
                    )
                    self._conn.send_and_get_reply(
                        self._new_method_call(sess_addr, "Close")
                    )
                except Exception:
                    pass
                self._session_handle = None
        finally:
            try:
                self._conn.close()
            except Exception:
                pass


def create_ptt(config: AudioConfig) -> PTTListener:
    """Instantiate the configured or auto-detected push-to-talk listener."""
    backend = config.ptt_backend

    if backend == "auto":
        if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
            try:
                return HyprlandPTT(
                    key_name=config.ptt_key,
                    socket_path=config.socket_path,
                )
            except Exception:
                pass
        if os.environ.get("SWAYSOCK") and shutil.which("swaymsg"):
            try:
                return SwayPTT(
                    key_name=config.ptt_key,
                    socket_path=config.socket_path,
                )
            except Exception:
                pass
        try:
            return EvdevPTT(config.ptt_key)
        except PermissionError:
            pass
        if os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            try:
                return PortalPTT(key_name=config.ptt_key)
            except Exception:
                pass
        if _is_gnome_session() and shutil.which("gsettings"):
            try:
                return GnomePTT(
                    key_name=config.ptt_key,
                    socket_path=config.socket_path,
                )
            except Exception:
                pass
        return TerminalPTT()

    if backend == "hyprland":
        return HyprlandPTT(
            key_name=config.ptt_key,
            socket_path=config.socket_path,
        )
    if backend == "sway":
        return SwayPTT(
            key_name=config.ptt_key,
            socket_path=config.socket_path,
        )
    if backend == "portal":
        return PortalPTT(key_name=config.ptt_key)
    if backend == "gnome":
        return GnomePTT(
            key_name=config.ptt_key,
            socket_path=config.socket_path,
        )
    if backend == "terminal":
        return TerminalPTT()
    if backend == "socket":
        return SocketPTT(config.socket_path)
    if backend == "evdev":
        return EvdevPTT(config.ptt_key)
    raise ValueError(f"Unsupported ptt_backend: {backend!r}")


def send_ptt_signal(
    action: str,
    socket_path: str = "/tmp/ostrich-audio-ptt.sock",
) -> None:
    """Send 'start', 'stop', or 'toggle' to a running SocketPTT listener."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(socket_path)
        client.sendall(action.encode("utf-8"))


def cli_main(argv: list[str] | None = None) -> None:
    """CLI entrypoint (`ostrich-ptt`) invoked by compositor/GNOME keybinds."""
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in {"start", "stop", "toggle"}:
        print("Usage: ostrich-ptt <start|stop|toggle> [socket_path]")
        raise SystemExit(2)
    sock = args[1] if len(args) > 1 else "/tmp/ostrich-audio-ptt.sock"
    send_ptt_signal(args[0], sock)


if __name__ == "__main__":
    cli_main()

#!/usr/bin/env python3
"""GTK4 / Libadwaita desktop front end for AirTele."""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from airtele_core.context_grabber import ContextGrabber
from airtele_core.gesture_detector import Gesture, GestureState, GestureStateMachine, classify_hand
from airtele_core.network_sync import AirTeleServer, Peer, discover_peers, request_drop

APP_ID = "io.github.veiledecho.AirTele"
CONFIG_DIR = Path.home() / ".config" / "airtele"
CONFIG_FILE = CONFIG_DIR / "config.json"


def load_config() -> dict:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_FILE.exists():
        CONFIG_FILE.chmod(0o600)
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    data = {"pin": secrets.token_urlsafe(12), "capture_mode": "smart", "fps": 12}
    CONFIG_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    CONFIG_FILE.chmod(0o600)
    return data


class AirTeleWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="AirTele", default_width=820, default_height=620)
        self.config = load_config()
        self._camera_stop = threading.Event()
        self._shutdown = threading.Event()
        self._camera_thread: threading.Thread | None = None
        self._camera_enabled = False
        self._locked = False
        self._resume_after_unlock = False
        self._last_received: Path | None = None
        self._pause_when_locked = False
        self._screen_subscription = 0
        self._camera_lock = threading.Lock()
        self.grabber = ContextGrabber(self.config.get("capture_mode", "smart"))
        self.server = AirTeleServer(self.config["pin"], name=os.uname().nodename)
        self.server.start()
        self.state_machine = GestureStateMachine(
            on_grab=self._on_grab,
            on_drop=self._on_drop,
            on_state=self._on_state,
        )

        header = Adw.HeaderBar()
        settings_button = Gtk.Button.new_from_icon_name("emblem-system-symbolic")
        settings_button.set_tooltip_text("Preferences")
        settings_button.connect("clicked", self._show_preferences)
        header.pack_end(settings_button)
        self.set_titlebar(header)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        outer.set_margin_top(18)
        outer.set_margin_bottom(18)
        outer.set_margin_start(22)
        outer.set_margin_end(22)
        self.set_content(outer)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        title = Gtk.Label(label="AirTele")
        title.add_css_class("title-1")
        title.set_halign(Gtk.Align.START)
        top.append(title)
        self.state_label = Gtk.Label(label="IDLE")
        self.state_label.add_css_class("success")
        self.state_label.add_css_class("caption")
        self.state_label.set_halign(Gtk.Align.END)
        top.append(self.state_label)
        outer.append(top)
        pairing = Gtk.Label(label=f"Pairing PIN: {self.config['pin']}")
        pairing.set_halign(Gtk.Align.START)
        pairing.add_css_class("dim-label")
        outer.append(pairing)

        self.preview = Gtk.Picture()
        self.preview.set_size_request(640, 360)
        self.preview.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.preview.add_css_class("card")
        outer.append(self.preview)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.camera_button = Gtk.Button(label="Start camera")
        self.camera_button.add_css_class("suggested-action")
        self.camera_button.connect("clicked", self._toggle_camera)
        controls.append(self.camera_button)
        self.status_message = Gtk.Label(label="Camera paused")
        self.status_message.set_halign(Gtk.Align.START)
        controls.append(self.status_message)
        outer.append(controls)

        peer_heading = Gtk.Label(label="Nearby devices")
        peer_heading.add_css_class("title-3")
        peer_heading.set_halign(Gtk.Align.START)
        outer.append(peer_heading)
        self.peer_list = Gtk.ListBox()
        self.peer_list.add_css_class("boxed-list")
        self.peer_list.set_selection_mode(Gtk.SelectionMode.NONE)
        scroller = Gtk.ScrolledWindow()
        scroller.set_min_content_height(120)
        scroller.set_child(self.peer_list)
        outer.append(scroller)
        self._peer_refresh_thread = threading.Thread(target=self._refresh_peers, daemon=True)
        self._peer_refresh_thread.start()
        self.connect("close-request", self._on_close)

    def _toggle_camera(self, _button: Gtk.Button) -> None:
        if self._camera_enabled:
            self._stop_camera()
        else:
            self._start_camera()

    def _start_camera(self) -> None:
        if self._locked:
            self.status_message.set_text("Camera is paused while the screen is locked")
            return
        self._camera_stop.clear()
        self._camera_enabled = True
        self.camera_button.set_label("Stop camera")
        self.status_message.set_text("Starting camera…")
        self._camera_thread = threading.Thread(target=self._camera_loop, daemon=True)
        self._camera_thread.start()

    def _stop_camera(self) -> None:
        self._camera_enabled = False
        self._camera_stop.set()
        self.camera_button.set_label("Start camera")
        self.status_message.set_text("Camera paused")

    def _camera_loop(self) -> None:
        try:
            import cv2
            import mediapipe as mp
        except ImportError as error:
            GLib.idle_add(self._set_message, f"Camera dependencies unavailable: {error}")
            GLib.idle_add(self._set_camera_stopped)
            return
        capture = cv2.VideoCapture(0)
        if not capture.isOpened():
            capture.release()
            GLib.idle_add(self._set_message, "Could not open a camera")
            GLib.idle_add(self._set_camera_stopped)
            return
        fps = max(5, min(30, int(self.config.get("fps", 12))))
        interval = 1.0 / fps
        try:
            with mp.solutions.hands.Hands(
                static_image_mode=False,
                max_num_hands=1,
                min_detection_confidence=float(
                    self.config.get("detection_confidence", 0.65)
                ),
                min_tracking_confidence=0.55,
            ) as hands:
                while not self._camera_stop.is_set():
                    started = time.monotonic()
                    ok, frame = capture.read()
                    if not ok:
                        GLib.idle_add(self._set_message, "Camera frame unavailable")
                        break
                    frame = cv2.flip(frame, 1)
                    result = hands.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    if result.multi_hand_landmarks:
                        hand = result.multi_hand_landmarks[0]
                        mp.solutions.drawing_utils.draw_landmarks(
                            frame, hand, mp.solutions.hands.HAND_CONNECTIONS
                        )
                        self.state_machine.update(
                            classify_hand(hand.landmark), time.monotonic()
                        )
                    else:
                        self.state_machine.update(Gesture.OTHER, time.monotonic())
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    height, width, _ = rgb.shape
                    pixels = GLib.Bytes.new(rgb.tobytes())
                    texture = Gdk.MemoryTexture.new(
                        width,
                        height,
                        Gdk.MemoryFormat.R8G8B8,
                        pixels,
                        width * 3,
                    )
                    GLib.idle_add(self._set_preview, texture)
                    self._camera_stop.wait(max(0, interval - (time.monotonic() - started)))
        finally:
            capture.release()
            GLib.idle_add(self._set_camera_stopped)

    def _set_camera_stopped(self) -> bool:
        self._camera_enabled = False
        self.camera_button.set_label("Start camera")
        return GLib.SOURCE_REMOVE

    def _set_message(self, message: str) -> bool:
        self.status_message.set_text(message)
        return GLib.SOURCE_REMOVE

    def _set_preview(self, texture: Gdk.Texture) -> bool:
        self.preview.set_paintable(texture)
        return GLib.SOURCE_REMOVE

    def _on_state(self, state: GestureState) -> None:
        GLib.idle_add(self._set_state_label, state.value)

    def _set_state_label(self, value: str) -> bool:
        self.state_label.set_text(value)
        return GLib.SOURCE_REMOVE

    def _on_grab(self) -> None:
        threading.Thread(target=self._capture_and_stage, daemon=True).start()

    def _capture_and_stage(self) -> None:
        try:
            path = self.grabber.capture()
            self.server.stage(path)
            GLib.idle_add(self._set_message, f"Grabbed {path.name} — ready to drop")
            GLib.idle_add(self._notify, "Grabbed!", f"{path.name} is ready to send.")
        except (OSError, RuntimeError, ValueError) as error:
            GLib.idle_add(self._set_message, f"Capture failed: {error}")

    def _on_drop(self) -> None:
        threading.Thread(target=self._drop_from_peer, daemon=True).start()

    def _drop_from_peer(self) -> None:
        peers = [peer for peer in discover_peers(listen_for=1.5) if peer.staged]
        if not peers:
            GLib.idle_add(self._set_message, "No staged AirTele peer found")
            return
        destination = Path.home() / "Downloads" / "AirTele"
        try:
            received = request_drop(peers[0], self.config["pin"], destination)
            self._last_received = received
            GLib.idle_add(self._set_message, f"Received {received.name}")
            GLib.idle_add(self._notify, "Dropped!", f"Saved to {received}")
        except (OSError, PermissionError, ValueError) as error:
            GLib.idle_add(self._set_message, f"Transfer failed: {error}")
        finally:
            GLib.idle_add(self._set_state_label, GestureState.IDLE.value)

    def _refresh_peers(self) -> None:
        while not self._shutdown.wait(3.0):
            peers = discover_peers(listen_for=0.5)
            GLib.idle_add(self._render_peers, peers)

    def _render_peers(self, peers: list[Peer]) -> bool:
        child = self.peer_list.get_first_child()
        while child:
            next_child = child.get_next_sibling()
            self.peer_list.remove(child)
            child = next_child
        for peer in peers:
            row = Adw.ActionRow(
                title=peer.name,
                subtitle=f"{peer.os_name} · {peer.host} · {'Ready to drop' if peer.staged else 'Online'}",
            )
            row.set_activatable(peer.staged)
            row.connect("activated", lambda _row, target=peer: self._receive_from(target))
            self.peer_list.append(row)
        return GLib.SOURCE_REMOVE

    def _receive_from(self, peer: Peer) -> None:
        threading.Thread(target=self._receive_worker, args=(peer,), daemon=True).start()

    def _receive_worker(self, peer: Peer) -> None:
        try:
            saved = request_drop(
                peer, self.config["pin"], Path.home() / "Downloads" / "AirTele"
            )
            self._last_received = saved
            GLib.idle_add(self._set_message, f"Received {saved.name}")
            GLib.idle_add(self._notify, "Dropped!", f"Saved to {saved}")
        except (OSError, PermissionError, ValueError) as error:
            GLib.idle_add(self._set_message, f"Transfer failed: {error}")

    def _notify(self, title: str, message: str) -> bool:
        notification = Gio.Notification.new(title)
        notification.set_body(message)
        if self._last_received and self._last_received.is_file():
            notification.set_default_action("app.open-last")
        self.get_application().send_notification(None, notification)
        return GLib.SOURCE_REMOVE

    def _show_preferences(self, _button: Gtk.Button) -> None:
        window = Adw.PreferencesWindow(transient_for=self, modal=True)
        page = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")
        group = Adw.PreferencesGroup(title="Capture and performance")
        mode = Gtk.StringList.new(["Smart", "Screenshot only", "Clipboard only"])
        mode_row = Adw.ComboRow(title="Capture mode", model=mode)
        modes = ["smart", "screenshot", "clipboard"]
        current = self.config.get("capture_mode", "smart")
        mode_row.set_selected(modes.index(current) if current in modes else 0)
        mode_row.connect("notify::selected", self._change_capture_mode, modes)
        group.add(mode_row)
        fps_row = Adw.SpinRow.new_with_range(5, 30, 1)
        fps_row.set_title("Target camera FPS")
        fps_row.set_value(float(self.config.get("fps", 12)))
        fps_row.connect("notify::value", self._change_fps)
        group.add(fps_row)
        confidence_row = Adw.SpinRow.new_with_range(0.30, 0.95, 0.05)
        confidence_row.set_title("Detection confidence")
        confidence_row.set_value(float(self.config.get("detection_confidence", 0.65)))
        confidence_row.connect("notify::value", self._change_confidence)
        group.add(confidence_row)
        pause_row = Adw.SwitchRow(title="Pause camera while screen is locked")
        pause_row.set_active(self._pause_when_locked)
        pause_row.connect("notify::active", self._change_lock_pause)
        group.add(pause_row)
        page.add(group)
        window.add(page)
        window.present()

    def _save_config(self) -> None:
        CONFIG_FILE.write_text(json.dumps(self.config, indent=2), encoding="utf-8")
        CONFIG_FILE.chmod(0o600)

    def _change_capture_mode(self, row: Adw.ComboRow, _pspec: object, modes: list[str]) -> None:
        self.config["capture_mode"] = modes[row.get_selected()]
        self.grabber.mode = self.config["capture_mode"]
        self._save_config()

    def _change_fps(self, row: Adw.SpinRow, _pspec: object) -> None:
        self.config["fps"] = int(row.get_value())
        self._save_config()

    def _change_confidence(self, row: Adw.SpinRow, _pspec: object) -> None:
        self.config["detection_confidence"] = row.get_value()
        self._save_config()

    def _change_lock_pause(self, row: Adw.SwitchRow, _pspec: object) -> None:
        self._pause_when_locked = row.get_active()
        if self._pause_when_locked and not self._screen_subscription:
            connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self._screen_subscription = connection.signal_subscribe(
                "org.gnome.ScreenSaver",
                "org.gnome.ScreenSaver",
                "ActiveChanged",
                "/org/gnome/ScreenSaver",
                None,
                Gio.DBusSignalFlags.NONE,
                self._screen_lock_changed,
            )
        elif not self._pause_when_locked and self._screen_subscription:
            Gio.bus_get_sync(Gio.BusType.SESSION, None).signal_unsubscribe(
                self._screen_subscription
            )
            self._screen_subscription = 0

    def _screen_lock_changed(
        self, _connection: Gio.DBusConnection, _sender: str, _path: str,
        _interface: str, _signal: str, parameters: GLib.Variant,
    ) -> None:
        locked = bool(parameters.unpack()[0])
        self._locked = locked
        if locked and self._camera_enabled:
            self._resume_after_unlock = True
            self._stop_camera()
        elif not locked and self._resume_after_unlock:
            self._resume_after_unlock = False
            self._start_camera()

    def _on_close(self, _window: Gtk.Window) -> bool:
        self._camera_stop.set()
        self._shutdown.set()
        self.server.close()
        return False


class AirTeleApplication(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.connect("activate", self._activate)
        open_action = Gio.SimpleAction.new("open-last", None)
        open_action.connect("activate", self._open_last)
        self.add_action(open_action)
        self.set_resource_base_path("/io/github/veiledecho/AirTele")

    def _activate(self, app: Adw.Application) -> None:
        window = app.get_active_window()
        if window is None:
            window = AirTeleWindow(app)
        window.present()

    def _open_last(self, _action: Gio.SimpleAction, _parameter: GLib.Variant | None) -> None:
        window = self.get_active_window()
        if isinstance(window, AirTeleWindow) and window._last_received:
            Gio.AppInfo.launch_default_for_uri(window._last_received.as_uri(), None)


def main() -> None:
    Adw.init()
    app = AirTeleApplication()
    app.run(None)


if __name__ == "__main__":
    main()

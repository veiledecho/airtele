# AirTele

AirTele is an open-source LAN handoff prototype for Linux desktops and Android.
It combines a small Python engine, an optional GTK4/Libadwaita dashboard, and an
Android companion app. It is not affiliated with Huawei.

## What works

- Palm/fist landmark classification and a debounced Open Palm → Fist → Open Palm
  state machine.
- Local context staging, UDP peer announcements, PIN-derived authenticated
  pairing, and one-file LAN handoff.
- Linux GTK dashboard with camera preview, peers, capture controls, and
  background-thread updates marshalled through `GLib.idle_add`.
- Android CameraX/MediaPipe starter app with a foreground camera service,
  Quick Settings tile, LAN receive, clipboard staging, and Downloads saving.

The direct-transfer protocol authenticates peers but does not encrypt payloads;
use only on a trusted LAN. Do not reuse the PIN used for any other service.
Transfers are initiated by an explicit drop gesture, and filenames are reduced
to safe basenames before writing.

## Repository layout

```text
desktop-core/             Python package and focused unit tests
linux_gtk_app/            GTK4 + Libadwaita dashboard
android-app/              Kotlin/Compose/CameraX companion
install_arch.sh           Arch Linux setup and launcher integration
```

## Linux / Arch

Run `./install_arch.sh`, then launch **AirTele** from the app grid or run
`airtele` in the activated virtual environment. The first run requests camera
access through normal device permissions. Clipboard support uses `wl-paste`;
screenshots use `gnome-screenshot` when available. Run
`PYTHONPATH=. python -m unittest discover -s tests` from `desktop-core/` for the
core tests.

## Android

Open `android-app/` in Android Studio and build with JDK 17 / Android SDK 35.
Enter the same pairing PIN configured on the desktop, then enable listening.
Camera foreground-service and notification permissions are requested at
runtime. Android can stage clipboard text and can receive files into Downloads. The
Android starter currently stages text clipboard content; it does not capture
screenshots or clipboard images.

## Pairing and LAN behavior

The desktop pairing PIN is stored in
`~/.config/airtele/config.json` with mode `0600`; the installer creates a
random one on first launch. Both peers derive the pairing key locally and prove
knowledge of it using a one-time server challenge. The PIN itself is never sent
in the protocol. UDP announcements contain only the peer name, address, port,
and staging status; pairing credentials are not broadcast. Restrict the
firewall to trusted local networks.

The GTK app intentionally keeps camera, discovery, and HTTP serving off the
main loop. GTK mutations from worker threads are dispatched with
`GLib.idle_add`.

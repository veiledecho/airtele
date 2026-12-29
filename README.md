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

Install `android-app/` with Android Studio (JDK 17 / SDK 35), or run
`scripts/build-android-apk.sh` on a machine with Gradle 8.9+ and the Android SDK
configured. The script writes `dist/AirTele-debug.apk`. The
**Build Android APK** GitHub Actions workflow builds the same APK and publishes
it as a downloadable workflow artifact.

Enter the same pairing PIN configured on the desktop, then enable listening.
Camera foreground-service and notification permissions are requested at
runtime. Android can stage clipboard text and can receive files into Downloads. The
Android app can also import an image through Android's Share action or stage
an image URI copied to the clipboard. Android screenshot capture is not
implemented.

To send a phone image, use the phone Gallery's **Share → AirTele**, then start
listening if prompted. On the PC, show a closed fist and open your palm to
receive it into `Downloads/AirTele`. To send a PC image, copy it as an image
(`wl-copy --type image/png < photo.png` on Wayland), make the open-palm → fist
gesture on the PC, then use fist → open-palm on the phone.

## Windows PC + Android phone

The Windows side currently runs the shared **command-line transfer engine**;
the camera/gesture dashboard is Linux-only. Use native Windows rather than WSL
for transfers: Windows can access its webcam/files directly, while WSL2's
default NAT networking can block LAN UDP discovery and its webcam access is
limited.

1. Install Python 3.11 or 3.12 from python.org and select **Add python.exe to
   PATH**. In PowerShell, clone and install the Windows engine:

   ```powershell
   git clone https://github.com/veiledecho/airtele.git
   cd airtele
   py -3.11 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   python -m pip install -e ".\desktop-core[vision]"
   ```

2. Connect the phone and PC to the same trusted Wi-Fi. In Windows Defender
   Firewall, allow Python on **Private networks only** if Windows prompts.
   The protocol uses UDP port `54321` for discovery and a dynamically chosen
   TCP port for transfers. Android's local HTTP connection is authenticated
   with the PIN but not encrypted; do not use an untrusted/public Wi-Fi.

3. Install `AirTele-debug.apk` on Android, open AirTele, enter a shared PIN of
   at least six characters, and tap **Start listening** to grant camera and
   notification access. To send a phone image, share it from Gallery to
   AirTele. On Windows, run `airtele peers --listen-for 5`, then use the
   announced `host` and `port` in:

   ```powershell
   airtele drop 192.168.1.25 54322 --pin "your-shared-pin" --destination "$HOME\Downloads\AirTele"
   ```

   Replace the example address and port with those shown by peer discovery.
   Windows does not run the camera gesture UI, so this command performs the
   receiving drop directly.

4. To send a PC image to the phone, keep AirTele listening on the phone and
   run this in PowerShell, using the same PIN:

   ```powershell
   airtele listen "$HOME\Pictures\photo.jpg" --pin "your-shared-pin"
   ```

   Keep that terminal open. Make the fist → open-palm drop gesture on the
   phone; the image is saved to `Download/AirTele`. Press Ctrl+C in PowerShell
   when finished.

You can run `airtele peers --listen-for 5` to check LAN discovery at either
end. WSL is suitable for development or core tests, but use native Windows for
this phone-to-PC flow. WSLg is not a supported replacement for the Windows
camera client.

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

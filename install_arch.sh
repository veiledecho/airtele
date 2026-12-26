#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${HOME}/.local/share/airtele"
BIN_DIR="${HOME}/.local/bin"
DESKTOP_DIR="${HOME}/.local/share/applications"

sudo pacman -S --needed python python-gobject gtk4 libadwaita wl-clipboard \
  gnome-screenshot opencv base-devel

mkdir -p "${APP_DIR}" "${BIN_DIR}" "${DESKTOP_DIR}"
cp -a "${ROOT}/desktop-core" "${APP_DIR}/"
cp -a "${ROOT}/linux_gtk_app" "${APP_DIR}/"
python -m venv --system-site-packages "${APP_DIR}/.venv"
"${APP_DIR}/.venv/bin/python" -m pip install --upgrade pip
"${APP_DIR}/.venv/bin/python" -m pip install -e "${APP_DIR}/desktop-core[vision]"

cat >"${BIN_DIR}/airtele" <<EOF
#!/usr/bin/env bash
exec "${APP_DIR}/.venv/bin/python" "${APP_DIR}/linux_gtk_app/main.py" "\$@"
EOF
chmod +x "${BIN_DIR}/airtele"

cat >"${DESKTOP_DIR}/airtele.desktop" <<EOF
[Desktop Entry]
Name=AirTele
Comment=Gesture-driven local file handoff
Exec=${BIN_DIR}/airtele
Icon=bluetooth
Terminal=false
Type=Application
Categories=Utility;Network;
StartupNotify=true
EOF
chmod +x "${DESKTOP_DIR}/airtele.desktop"
printf 'AirTele installed. Ensure %s is on PATH, then launch it from GNOME.\n' "${BIN_DIR}"

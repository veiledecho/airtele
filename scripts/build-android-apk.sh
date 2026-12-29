#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ANDROID_DIR="${ROOT}/android-app"
APK="${ANDROID_DIR}/app/build/outputs/apk/debug/app-debug.apk"

if [[ -x "${ANDROID_DIR}/gradlew" ]]; then
  GRADLE="${ANDROID_DIR}/gradlew"
elif command -v gradle >/dev/null 2>&1; then
  GRADLE="$(command -v gradle)"
else
  echo "Gradle 8.9+ is required. Install it or open android-app/ with Android Studio." >&2
  exit 1
fi

if [[ -z "${ANDROID_HOME:-}${ANDROID_SDK_ROOT:-}" ]]; then
  echo "Android SDK is required. Set ANDROID_HOME or ANDROID_SDK_ROOT." >&2
  exit 1
fi

"${GRADLE}" --no-daemon -p "${ANDROID_DIR}" :app:assembleDebug
if [[ ! -s "${APK}" ]]; then
  echo "Gradle completed without producing ${APK}" >&2
  exit 1
fi

mkdir -p "${ROOT}/dist"
cp "${APK}" "${ROOT}/dist/AirTele-debug.apk"
printf 'APK ready: %s\n' "${ROOT}/dist/AirTele-debug.apk"

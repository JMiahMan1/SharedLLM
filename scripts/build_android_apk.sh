#!/usr/bin/env bash
set -euo pipefail

# Build a Jarvis Android APK for a specific app flavor.
#
# Usage:
#   scripts/build_android_apk.sh [--flavor full|beloved|family|kiosk|<slug>] [--type debug|release] [--clean]
#
# Examples:
#   scripts/build_android_apk.sh --flavor full --type release
#   scripts/build_android_apk.sh --flavor beloved --type debug
#   scripts/build_android_apk.sh --flavor family
#
# Notes:
# - Flavors share the same codebase/libraries; only app id/name/start route/icon
#   resources and flavor metadata differ.
# - "full" preserves the default Jarvis OS package/name behavior.

usage() {
  sed -n '1,40p' "$0" | sed 's/^# \{0,1\}//'
}

FLAVOR="full"
BUILD_TYPE="debug"
DO_CLEAN="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --flavor)
      FLAVOR="${2:-}"; shift 2 ;;
    --type)
      BUILD_TYPE="${2:-}"; shift 2 ;;
    --clean)
      DO_CLEAN="true"; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2 ;;
  esac
done

if [[ -z "$FLAVOR" ]]; then
  echo "Missing --flavor value" >&2
  exit 2
fi
if [[ "$BUILD_TYPE" != "debug" && "$BUILD_TYPE" != "release" ]]; then
  echo "Invalid --type '$BUILD_TYPE' (expected debug or release)" >&2
  exit 2
fi

# Safe slug: letters/digits/_/- only; no household-specific values required.
if ! [[ "$FLAVOR" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ ]]; then
  echo "Invalid flavor '$FLAVOR'. Use a lowercase slug (letters/digits/_/-)." >&2
  exit 2
fi

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UI_DIR="$ROOT_DIR/services/ui"
ANDROID_DIR="$UI_DIR/android"

if [[ ! -d "$ANDROID_DIR" ]]; then
  echo "Android project not found at $ANDROID_DIR" >&2
  exit 1
fi

FLAVOR_CAP="$(printf '%s' "$FLAVOR" | awk '{print toupper(substr($0,1,1)) substr($0,2)}')"
TYPE_CAP="$(printf '%s' "$BUILD_TYPE" | awk '{print toupper(substr($0,1,1)) substr($0,2)}')"
TASK="assemble${FLAVOR_CAP}${TYPE_CAP}"

echo "==> Building Jarvis APK"
echo "    flavor: $FLAVOR"
echo "    type:   $BUILD_TYPE"
echo "    task:   $TASK"

cd "$UI_DIR"
if [[ ! -d node_modules ]]; then
  echo "==> Installing UI dependencies (npm ci)"
  npm ci
fi

echo "==> Building web assets"
npm run build

echo "==> Syncing Capacitor Android project"
npx cap sync android

cd "$ANDROID_DIR"
chmod +x ./gradlew

if [[ "$DO_CLEAN" == "true" ]]; then
  echo "==> Cleaning"
  ./gradlew clean
fi

echo "==> Gradle $TASK"
./gradlew "$TASK"

APK_DIR="$ANDROID_DIR/app/build/outputs/apk/$FLAVOR/$BUILD_TYPE"
echo "==> APK output(s):"
ls -lh "$APK_DIR"/*.apk

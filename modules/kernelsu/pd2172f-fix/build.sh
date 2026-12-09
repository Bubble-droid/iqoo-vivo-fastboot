#!/usr/bin/env bash
# Build / prepare the PD2172F UDFPS fix KernelSU module.
#
# The module needs two dex files under dex/:
#   autoenroll.jar — built here from daemon/AutoEnroll.java (javac + d8).
#   fpui.dex       — extracted from the device's stock FingerprintUI. It is
#                    firmware-derived, so it is NOT committed; run this script
#                    with a device connected to fetch it.
#
# Usage:
#   ./build.sh                 # build autoenroll.jar and fetch fpui.dex via adb
#   ./build.sh --no-fetch      # only rebuild autoenroll.jar
#   ./build.sh --flash         # after building, install module via KernelSU

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DEX_DIR="$HERE/dex"
mkdir -p "$DEX_DIR"

# --- tools -------------------------------------------------------------------
D8="${D8:-d8}"
JAVAC="${JAVAC:-javac}"
ADB="${ADB:-adb}"

die() { printf 'build.sh: %s\n' "$*" >&2; exit 2; }
command -v "$JAVAC" >/dev/null || die "javac not found (install a JDK)"
command -v "$D8" >/dev/null || die "d8 not found (install Android build-tools and set D8)"

# --- build daemon dex --------------------------------------------------------
BUILD_TMP="$(mktemp -d)"
trap 'rm -rf "$BUILD_TMP"' EXIT
cp "$HERE/daemon/AutoEnroll.java" "$BUILD_TMP/"
(
  cd "$BUILD_TMP"
  "$JAVAC" -source 8 -target 8 AutoEnroll.java 2>/dev/null
  "$D8" --output . AutoEnroll.class 2>/dev/null
  python3 - "$DEX_DIR/autoenroll.jar" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], 'w') as z:
    z.write('classes.dex', 'classes.dex')
PY
)
printf 'built %s\n' "$DEX_DIR/autoenroll.jar"

# --- fetch stock FingerprintUI dex ------------------------------------------
NO_FETCH=0
FLASH=0
for a in "$@"; do
  case "$a" in
    --no-fetch) NO_FETCH=1 ;;
    --flash) FLASH=1 ;;
  esac
done

if [ "$NO_FETCH" -eq 0 ]; then
  # Prefer the firmware-derived dex already extracted in the main repo's work
  # area (it is not committed there either). Fall back to a device APK.
  ROOT_DIR="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || echo "$HERE/../..")"
  FPUI_SRC="${FPUI_SRC:-$ROOT_DIR/.agents/works/fod-fix/tmp/fpui/classes.dex}"
  if [ -f "$FPUI_SRC" ]; then
    cp "$FPUI_SRC" "$DEX_DIR/fpui.dex"
    printf 'copied %s -> %s\n' "$FPUI_SRC" "$DEX_DIR/fpui.dex"
  else
    command -v "$ADB" >/dev/null || die "adb not found"
    "$ADB" get-state >/dev/null 2>&1 || die "no device connected"
    FPUI_PATH="$("$ADB" shell 'pm path com.vivo.fingerprintui 2>/dev/null | head -1 | cut -d: -f2' | tr -d '\r')"
    [ -n "$FPUI_PATH" ] || die "cannot locate FingerprintUI apk on device; set FPUI_SRC"
    APK_TMP="$BUILD_TMP/fpui.apk"
    "$ADB" pull "$FPUI_PATH" "$APK_TMP" >/dev/null
    unzip -p "$APK_TMP" classes.dex > "$DEX_DIR/fpui.dex" \
      || die "failed to extract classes.dex from $FPUI_PATH"
    printf 'fetched %s -> %s\n' "$FPUI_PATH" "$DEX_DIR/fpui.dex"
  fi
fi

[ -f "$DEX_DIR/fpui.dex" ] || die "$DEX_DIR/fpui.dex missing; run without --no-fetch once"

# --- optional install --------------------------------------------------------
if [ "$FLASH" -eq 1 ]; then
  printf 'Install this module in KernelSU manually, or copy to /data/adb/modules/.\n'
  printf 'Module dir: %s\n' "$HERE"
fi

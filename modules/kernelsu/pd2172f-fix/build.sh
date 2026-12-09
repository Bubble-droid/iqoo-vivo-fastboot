#!/usr/bin/env bash
# Build the PD2172F UDFPS fix KernelSU module.
#
# The module needs two dex files under dex/:
#   autoenroll.jar — built here from daemon/AutoEnroll.java (javac + d8).
#   fpui.dex       — firmware-derived stock FingerprintUI dex, downloaded by
#                    dev/fetch-resources.sh into .agents/resources/udfps-fix/.
#                    It is NOT committed. Run ./dev/fetch-resources.sh first.
#
# Both inputs come from the local repo, so this script is fully offline.
#
# Usage:
#   ./dev/fetch-resources.sh                  # once, to fetch fpui.dex
#   modules/kernelsu/pd2172f-fix/build.sh     # build autoenroll.jar + stage dex
#   ./build.sh --flash                        # print manual install instructions

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DEX_DIR="$HERE/dex"
mkdir -p "$DEX_DIR"

# --- tools -------------------------------------------------------------------
D8="${D8:-d8}"
JAVAC="${JAVAC:-javac}"

die() { printf 'build.sh: %s\n' "$*" >&2; exit 2; }
command -v "$JAVAC" >/dev/null || die "javac not found (install a JDK)"
command -v "$D8" >/dev/null || die "d8 not found (install Android build-tools and set D8)"

# --- locate the resource fetched by dev/fetch-resources.sh --------------------
ROOT_DIR="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null || echo "$HERE/../..")"
FPUI_BASE="${FPUI_BASE:-PD2172F_EX_A_15.3.19.0.W30.V000L1}"
FPUI_NAME="${FPUI_NAME:-fpui-dex-pd2172f-a15_${FPUI_BASE}.dex}"
FPUI_SRC="${FPUI_SRC:-$ROOT_DIR/.agents/resources/udfps-fix/$FPUI_NAME}"
[[ -f "$FPUI_SRC" ]] || die "$FPUI_SRC missing; run ./dev/fetch-resources.sh from the repo root"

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

cp "$FPUI_SRC" "$DEX_DIR/fpui.dex"
printf 'staged %s -> %s\n' "$FPUI_SRC" "$DEX_DIR/fpui.dex"

# --- optional install hint ---------------------------------------------------
FLASH=0
for a in "$@"; do
  case "$a" in
    --flash) FLASH=1 ;;
  esac
done
if [ "$FLASH" -eq 1 ]; then
  printf 'Install this module in KernelSU manually, or copy to /data/adb/modules/.\n'
  printf 'Module dir: %s\n' "$HERE"
fi

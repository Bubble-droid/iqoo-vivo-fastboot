#!/usr/bin/env bash
# Build the PD2172F display color mode fix KernelSU module.
#
# Pure Java daemon (javac + d8), no firmware-derived inputs. Produces the dex
# jar and an installable KernelSU module zip under build/out/modules/kernelsu/
# for manual installation; build intermediates live in build/tmp/modules/.
#
# Usage:
#   modules/kernelsu/pd2172f/display-color/build.sh [--no-zip]

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

source "$HERE/../../../common/build-lib.sh"
source "$HERE/../../../common/naming.sh"

STAGE_DIR="$MODULE_TMP_ROOT/pd2172f-display-color"
module_cleanup_add "$STAGE_DIR"
mkdir -p "$STAGE_DIR"

build_dex_jar "$STAGE_DIR/displaycolor.jar" "$HERE/daemon/DisplayColor.java"

NO_ZIP=0
for a in "$@"; do
  case "$a" in
    --no-zip) NO_ZIP=1 ;;
  esac
done

if [ "$NO_ZIP" -eq 0 ]; then
  VERSION="$(sed -n 's/^version=//p' "$HERE/module.prop" | head -1)"
  render_module_prop "$HERE/module.prop" "$STAGE_DIR/module.prop" "$MODULE_AUTHOR"
  OUT_DIR="${DISPLAY_COLOR_OUT_DIR:-$OUT_MODULES_ROOT/kernelsu}"
  mkdir -p "$OUT_DIR"
  ZIP="$OUT_DIR/pd2172f-display-color-${VERSION}.zip"
  pack_module_zip "$ZIP" "$HERE" \
    "module.prop=>$STAGE_DIR/module.prop" service.sh README.md \
    "dex/displaycolor.jar=>$STAGE_DIR/displaycolor.jar"
  printf '  install via KernelSU Manager -> Install from storage\n'
fi

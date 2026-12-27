#!/usr/bin/env bash
# Build the PD2172F UDFPS fix KernelSU module.
#
# The module needs two dex files inside the installable zip:
#   dex/autoenroll.jar — built here from daemon/AutoEnroll.java (javac + d8).
#   dex/fpui.dex       — firmware-derived stock FingerprintUI dex, downloaded by
#                        dev/prepare-inputs.sh into build/input/udfps-fix/.
#                        It is NOT committed. Run ./dev/prepare-inputs.sh first.
#
# Both inputs come from the local repo, so this script is fully offline. The
# installable KernelSU module zip is written to build/out/modules/kernelsu/ for
# manual installation; build intermediates live in build/tmp/modules/.
#
# Usage:
#   ./dev/prepare-inputs.sh                             # once, to fetch fpui.dex
#   modules/kernelsu/pd2172f/udfps/build.sh     # build dex + module zip
#   ./build.sh --no-zip                                 # build dex only

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

# --- shared build helpers ----------------------------------------------------
source "$HERE/../../../common/build-lib.sh"
source "$HERE/../../../common/naming.sh"

STAGE_DIR="$MODULE_TMP_ROOT/pd2172f-udfps"
module_cleanup_add "$STAGE_DIR"
mkdir -p "$STAGE_DIR"

# --- locate the resource fetched by dev/prepare-inputs.sh --------------------
FPUI_NAME="${FPUI_NAME:-fpui-dex-pd2172f-a15.dex}"
FPUI_DIR="$(module_input_dir udfps-fix)"
FPUI_SRC="${FPUI_SRC:-$FPUI_DIR/$FPUI_NAME}"
[[ -f "$FPUI_SRC" ]] || module_die "$FPUI_SRC missing; run ./dev/prepare-inputs.sh from the repo root"

# --- build daemon dex --------------------------------------------------------
build_dex_jar "$STAGE_DIR/autoenroll.jar" "$HERE/daemon/AutoEnroll.java"

cp "$FPUI_SRC" "$STAGE_DIR/fpui.dex"
printf 'staged %s -> %s\n' "$FPUI_SRC" "$STAGE_DIR/fpui.dex"

# --- package installable KernelSU module zip ---------------------------------
NO_ZIP=0
for a in "$@"; do
  case "$a" in
    --no-zip) NO_ZIP=1 ;;
  esac
done

if [ "$NO_ZIP" -eq 0 ]; then
  VERSION="$(sed -n 's/^version=//p' "$HERE/module.prop" | head -1)"
  render_module_prop "$HERE/module.prop" "$STAGE_DIR/module.prop" "$MODULE_AUTHOR"
  OUT_DIR="${UDFPS_OUT_DIR:-$OUT_MODULES_ROOT/kernelsu}"
  mkdir -p "$OUT_DIR"
  ZIP="$OUT_DIR/pd2172f-udfps-${VERSION}.zip"
  pack_module_zip "$ZIP" "$HERE" \
    "module.prop=>$STAGE_DIR/module.prop" service.sh README.md \
    "dex/autoenroll.jar=>$STAGE_DIR/autoenroll.jar" \
    "dex/fpui.dex=>$STAGE_DIR/fpui.dex"
  printf '  install via KernelSU Manager -> Install from storage\n'
fi

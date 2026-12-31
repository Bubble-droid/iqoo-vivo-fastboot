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
#   modules/kernelsu/pd2172f/udfps/build.sh             # build dex + module zip
#   modules/kernelsu/pd2172f/udfps/build.sh --no-zip    # build dex only

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

source "$HERE/../../../common/build-lib.sh"
source "$HERE/../../../common/naming.sh"

# --- locate the resource fetched by dev/prepare-inputs.sh --------------------
FPUI_NAME="${FPUI_NAME:-fpui-dex-pd2172f-a15.dex}"
FPUI_DIR="$(module_input_dir udfps-fix)"
FPUI_SRC="${FPUI_SRC:-$FPUI_DIR/$FPUI_NAME}"
[[ -f "$FPUI_SRC" ]] || module_die "$FPUI_SRC missing; run ./dev/prepare-inputs.sh from the repo root"

STAGE_DIR="$MODULE_TMP_ROOT/$MODEL_SEGMENT-udfps"
module_cleanup_add "$STAGE_DIR"
mkdir -p "$STAGE_DIR"

# --- build daemon dex --------------------------------------------------------
build_dex_jar "$STAGE_DIR/autoenroll.jar" "$HERE/daemon/AutoEnroll.java"

cp "$FPUI_SRC" "$STAGE_DIR/fpui.dex"
printf 'staged %s -> %s\n' "$FPUI_SRC" "$STAGE_DIR/fpui.dex"

render_kernelsu_service "$STAGE_DIR/service.sh" \
  --label "pd2172f-udfps" \
  --class-name AutoEnroll \
  --file dex/autoenroll.jar \
  --file dex/fpui.dex \
  --log-max-kb 1024 \
  --wait-path /dev/input/event4 \
  --wait-seconds 60 \
  --restore "/sys/class/vts/vivo_ts/status/lcd_on=1" \
  --restore "/sys/class/vts/vivo_ts/status/gesture=0"

# --- package installable KernelSU module zip ---------------------------------
package_kernelsu_module "$HERE" "$STAGE_DIR" \
  "${UDFPS_OUT_DIR:-$OUT_MODULES_ROOT/kernelsu}" "$@" \
  "dex/autoenroll.jar=>$STAGE_DIR/autoenroll.jar" \
  "dex/fpui.dex=>$STAGE_DIR/fpui.dex"

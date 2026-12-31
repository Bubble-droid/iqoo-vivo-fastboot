#!/usr/bin/env bash
# Build the PD2172F flashlight brightness bridge KernelSU module.
#
# Pure Java root daemon (javac + d8), no firmware-derived inputs. Produces the
# dex jar and an installable KernelSU module zip under
# build/out/modules/kernelsu/ for manual installation.
#
# Usage:
#   modules/kernelsu/pd2172f/flashlight/build.sh [--no-zip]

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

source "$HERE/../../../common/build-lib.sh"
source "$HERE/../../../common/naming.sh"

STAGE_DIR="$MODULE_TMP_ROOT/$MODEL_SEGMENT-flashlight"
module_cleanup_add "$STAGE_DIR"
mkdir -p "$STAGE_DIR"

build_dex_jar "$STAGE_DIR/flashlight.jar" "$HERE/daemon/FlashlightBridge.java"
render_kernelsu_service "$STAGE_DIR/service.sh" \
  --label "pd2172f-flashlight" \
  --class-name FlashlightBridge \
  --file dex/flashlight.jar
package_kernelsu_module "$HERE" "$STAGE_DIR" \
  "${FLASHLIGHT_OUT_DIR:-$OUT_MODULES_ROOT/kernelsu}" "$@" \
  "dex/flashlight.jar=>$STAGE_DIR/flashlight.jar"

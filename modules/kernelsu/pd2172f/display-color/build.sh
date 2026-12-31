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

STAGE_DIR="$MODULE_TMP_ROOT/$MODEL_SEGMENT-display-color"
module_cleanup_add "$STAGE_DIR"
mkdir -p "$STAGE_DIR"

build_dex_jar "$STAGE_DIR/displaycolor.jar" "$HERE/daemon/DisplayColor.java"
render_kernelsu_service "$STAGE_DIR/service.sh" \
  --label "pd2172f-display-color" \
  --class-name DisplayColor \
  --file dex/displaycolor.jar
package_kernelsu_module "$HERE" "$STAGE_DIR" \
  "${DISPLAY_COLOR_OUT_DIR:-$OUT_MODULES_ROOT/kernelsu}" "$@" \
  "dex/displaycolor.jar=>$STAGE_DIR/displaycolor.jar"

#!/usr/bin/env bash
# Build the PD2172F flashlight brightness Xposed module (libxposed API 102).
#
# Usage:
#   modules/xposed/pd2172f/flashlight/build.sh

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

source "$HERE/../../../common/build-lib.sh"
source "$HERE/../../../common/naming.sh"

build_xposed_module "$HERE" FlashlightFix "PD2172F Flashlight Brightness Fix" \
  com.android.systemui system

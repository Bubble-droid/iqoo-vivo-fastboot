#!/usr/bin/env bash
# Build the PD2172F SystemUI notification shade / QS and Launcher smoothness
# fix Xposed module (libxposed API 102).
#
# The APK is directly installable; shared build logic (metadata, manifest, dex
# and signing) lives in modules/common/build-lib.sh.
#
# Usage:
#   modules/xposed/pd2172f/shade/build.sh

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

source "$HERE/../../../common/build-lib.sh"
source "$HERE/../../../common/naming.sh"

build_xposed_module "$HERE" ShadeFix "PD2172F Shade & Launcher Smoothness Fix" \
  com.android.systemui com.android.launcher3

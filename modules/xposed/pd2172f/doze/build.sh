#!/usr/bin/env bash
# Build the PD2172F doze / AOD / screen-off UDFPS behavior fix Xposed module
# (libxposed API 102).
#
# The APK is directly installable; shared build logic (metadata, manifest, dex
# and signing) lives in modules/common/build-lib.sh.
#
# Usage:
#   modules/xposed/pd2172f/doze/build.sh

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

source "$HERE/../../../common/build-lib.sh"
source "$HERE/../../../common/naming.sh"

build_xposed_module "$HERE" DozeFix "PD2172F Doze Fix" com.android.systemui

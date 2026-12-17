#!/usr/bin/env bash
# Build the PD2172F display color mode fix KernelSU module.
#
# Pure Java daemon (javac + d8), no firmware-derived inputs. Produces the dex
# jar and an installable KernelSU module zip under resources/display-color-fix/.
#
# Usage:
#   modules/kernelsu/pd2172f-display-color/build.sh [--no-zip]

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DEX_DIR="$HERE/dex"
mkdir -p "$DEX_DIR"

source "$HERE/../../common/build-lib.sh"

build_dex_jar "$DEX_DIR/displaycolor.jar" "$HERE/daemon/DisplayColor.java"

NO_ZIP=0
for a in "$@"; do
  case "$a" in
    --no-zip) NO_ZIP=1 ;;
  esac
done

if [ "$NO_ZIP" -eq 0 ]; then
  VERSION="$(sed -n 's/^version=//p' "$HERE/module.prop" | head -1)"
  OUT_DIR="$ROOT_DIR/resources/display-color-fix"
  mkdir -p "$OUT_DIR"
  ZIP="$OUT_DIR/pd2172f-display-color-${VERSION}.zip"
  pack_module_zip "$ZIP" "$HERE" \
    module.prop service.sh README.md dex/displaycolor.jar
  printf '  install via KernelSU Manager -> Install from storage\n'
fi

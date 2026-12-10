#!/usr/bin/env bash
# Build the PD2172F UDFPS fix KernelSU module.
#
# The module needs two dex files under dex/:
#   autoenroll.jar — built here from daemon/AutoEnroll.java (javac + d8).
#   fpui.dex       — firmware-derived stock FingerprintUI dex, downloaded by
#                    dev/prepare-inputs.sh into .agents/resources/udfps-fix/.
#                    It is NOT committed. Run ./dev/prepare-inputs.sh first.
#
# Both inputs come from the local repo, so this script is fully offline.
# It also produces an installable KernelSU module zip under
# .agents/resources/udfps-fix/ for manual installation.
#
# Usage:
#   ./dev/prepare-inputs.sh                        # once, to fetch fpui.dex
#   modules/kernelsu/pd2172f-fix-udfps/build.sh    # build dex + module zip
#   ./build.sh --no-zip                            # build dex only

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DEX_DIR="$HERE/dex"
mkdir -p "$DEX_DIR"

# --- shared build helpers ----------------------------------------------------
source "$HERE/../../common/build-lib.sh"

# --- locate the resource fetched by dev/prepare-inputs.sh --------------------
FPUI_NAME="${FPUI_NAME:-fpui-dex-pd2172f-a15.dex}"
FPUI_SRC="${FPUI_SRC:-$ROOT_DIR/.agents/resources/udfps-fix/$FPUI_NAME}"
[[ -f "$FPUI_SRC" ]] || module_die "$FPUI_SRC missing; run ./dev/prepare-inputs.sh from the repo root"

# --- build daemon dex --------------------------------------------------------
build_dex_jar "$DEX_DIR/autoenroll.jar" "$HERE/daemon/AutoEnroll.java"

cp "$FPUI_SRC" "$DEX_DIR/fpui.dex"
printf 'staged %s -> %s\n' "$FPUI_SRC" "$DEX_DIR/fpui.dex"

# --- package installable KernelSU module zip ---------------------------------
NO_ZIP=0
for a in "$@"; do
  case "$a" in
    --no-zip) NO_ZIP=1 ;;
  esac
done

if [ "$NO_ZIP" -eq 0 ]; then
  VERSION="$(sed -n 's/^version=//p' "$HERE/module.prop" | head -1)"
  OUT_DIR="$ROOT_DIR/.agents/resources/udfps-fix"
  mkdir -p "$OUT_DIR"
  ZIP="$OUT_DIR/pd2172f-fix-udfps-${VERSION}.zip"
  pack_module_zip "$ZIP" "$HERE" \
    module.prop service.sh README.md dex/autoenroll.jar dex/fpui.dex
  printf '  install via KernelSU Manager -> Install from storage\n'
fi

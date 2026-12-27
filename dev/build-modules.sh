#!/usr/bin/env bash
# Build every KernelSU / Xposed module discovered under modules/.
#
# Scans modules/kernelsu and modules/xposed for build.sh files at any depth,
# so adding or moving a module needs no edit here. Artifacts are written to
# build/out/modules/ and installed manually after flashing; they are not part
# of the OTA / fastboot package.
#
# Usage:
#   ./dev/build-modules.sh
#   ./dev/build-modules.sh --dry-run
#   ./dev/build-modules.sh --skip brightness-fix --skip udfps-fix
#   ./dev/build-modules.sh --skip xposed/pd2172f/brightness-fix
#
# --skip accepts a module directory name, a path relative to its class
# directory, or a path relative to modules/. Repeat it or use a comma-separated
# list; SKIP_MODULES provides the same list from the environment.
#
# Requires javac, d8, aapt2 and apksigner (override with JAVAC / D8 / AAPT2 /
# APKSIGNER). A missing toolchain warns and skips the affected modules rather
# than failing the run.

set -euo pipefail

ROOT_DIR="$(git rev-parse --show-toplevel)"
cd "$ROOT_DIR"

say() { printf '%s\n' "$*" >&2; }
die() {
  printf 'build-modules: %s\n' "$*" >&2
  exit 2
}

usage() {
  cat <<'EOF'
Usage: dev/build-modules.sh [options]

Build all KernelSU / Xposed modules found under modules/.
Artifacts are written to build/out/modules/ for manual installation.

  -n, --dry-run     list discovered modules, build nothing
  --skip NAME       skip a module (repeatable or comma-separated)
  -h, --help        show this help

A skip name can be the module directory name (brightness-fix), a path relative
to its class directory (pd2172f/brightness-fix), or a path relative to modules/
(xposed/pd2172f/brightness-fix). SKIP_MODULES sets the same list.

Toolchain: javac, d8, aapt2, apksigner. Override with JAVAC, D8, AAPT2 and
APKSIGNER. Missing tools warn and skip modules instead of failing the run.
EOF
}

DRY_RUN=0
SKIP_LIST=""
while (($#)); do
  case "$1" in
  -n | --dry-run)
    DRY_RUN=1
    shift
    ;;
  --skip)
    (($# >= 2)) || die "--skip needs a module name"
    SKIP_LIST="${SKIP_LIST:+${SKIP_LIST},}$2"
    shift 2
    ;;
  --skip=*)
    SKIP_LIST="${SKIP_LIST:+${SKIP_LIST},}${1#--skip=}"
    shift
    ;;
  -h | --help)
    usage
    exit 0
    ;;
  *)
    die "unknown argument: $1 (try --help)"
    ;;
  esac
done
SKIP_LIST="${SKIP_MODULES:-}${SKIP_LIST:+,${SKIP_LIST}}"

SKIP_NAMES=()
if [[ -n "$SKIP_LIST" ]]; then
  IFS=',' read -r -a raw_skips <<<"$SKIP_LIST"
  for raw in "${raw_skips[@]}"; do
    name="$(printf '%s' "$raw" | tr -d '[:space:]')"
    [[ -n "$name" ]] || continue
    SKIP_NAMES+=("${name#./}")
  done
fi

is_skipped() {
  local class="$1" rel="$2" name="$3" raw
  for raw in ${SKIP_NAMES[@]+"${SKIP_NAMES[@]}"}; do
    if [[ "$raw" == "$name" || "$raw" == "$rel" || "$raw" == "$class/$rel" ]]; then
      return 0
    fi
  done
  return 1
}

MODULE_SCRIPTS=()
for class_dir in modules/kernelsu modules/xposed; do
  [[ -d "$class_dir" ]] || continue
  while IFS= read -r script; do
    MODULE_SCRIPTS+=("$script")
  done < <(find "$class_dir" -type f -name build.sh | LC_ALL=C sort)
done

((${#MODULE_SCRIPTS[@]})) || {
  say "build-modules: no module build.sh found under modules/kernelsu or modules/xposed"
  exit 0
}

JAVAC="${JAVAC:-javac}"
D8="${D8:-d8}"
AAPT2="${AAPT2:-aapt2}"
APKSIGNER="${APKSIGNER:-apksigner}"

# Report missing tools once; every module needs the same set because
# modules/common/build-lib.sh checks all four when sourced.
missing_tools=()
for tool in "$JAVAC" "$D8" "$AAPT2" "$APKSIGNER"; do
  command -v "$tool" >/dev/null 2>&1 || missing_tools+=("$tool")
done

for script in "${MODULE_SCRIPTS[@]}"; do
  class_rel="${script#modules/}"
  class="${class_rel%%/*}"
  rel="${class_rel#*/}"
  rel="${rel%/build.sh}"
  name="${rel##*/}"

  if is_skipped "$class" "$rel" "$name"; then
    say "build-modules: skipping $class/$rel (--skip)"
    continue
  fi

  if ((DRY_RUN)); then
    say "build-modules: would build $class/$rel ($script)"
    continue
  fi

  if ((${#missing_tools[@]})); then
    say "build-modules: missing tool(s): ${missing_tools[*]} (set JAVAC/D8/AAPT2/APKSIGNER); skipping $class/$rel"
    continue
  fi

  say "build-modules: building $class/$rel"
  JAVAC="$JAVAC" D8="$D8" AAPT2="$AAPT2" APKSIGNER="$APKSIGNER" "$script"
done

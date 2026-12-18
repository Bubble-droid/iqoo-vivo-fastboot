#!/usr/bin/env bash
# Shared helpers for building modules/ (KernelSU and Xposed) dex files.
#
# Sources common to several module builds live in modules/common/. Each
# module's build.sh sources this file, then calls build_dex_jar with its own
# sources; nothing here writes outside the module directory.
#
# Usage (from a module build.sh):
#   HERE="$(cd "$(dirname "$0")" && pwd)"
#   source "$(dirname "$HERE")"/common/build-lib.sh   # modules/<class>/module
#   build_dex_jar out.jar Source1.java Source2.java
#
# build_dex_jar <output.jar> <source...>
#   Compiles the sources with javac (Java 8 bytecode), dexes them with d8 and
#   packs the classes.dex into a jar usable as CLASSPATH for app_process or
#   as an Xposed module dex.

MODULES_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODULES_ROOT="$(dirname "$MODULES_LIB_DIR")"
ROOT_DIR="$(dirname "$MODULES_ROOT")"

D8="${D8:-d8}"
JAVAC="${JAVAC:-javac}"
AAPT2="${AAPT2:-aapt2}"
APKSIGNER="${APKSIGNER:-apksigner}"

module_die() { printf '%s: %s\n' "${0##*/}" "$*" >&2; exit 2; }

command -v "$JAVAC" >/dev/null || module_die "javac not found (install a JDK)"
command -v "$D8" >/dev/null || module_die "d8 not found (install Android build-tools and set D8)"
command -v "$AAPT2" >/dev/null || module_die "aapt2 not found (install Android build-tools and set AAPT2)"
command -v "$APKSIGNER" >/dev/null || module_die "apksigner not found (install Android build-tools and set APKSIGNER)"

# apksigner loads conscrypt's native library through System.loadLibrary().  JDK
# 24+ warns about that restricted method unless native access is enabled; pass
# the flag only when the JVM accepts it so older JDKs keep working.
apksigner_sign() {
  if "$APKSIGNER" -J-enable-native-access=ALL-UNNAMED version >/dev/null 2>&1; then
    "$APKSIGNER" -J-enable-native-access=ALL-UNNAMED "$@"
  else
    "$APKSIGNER" "$@"
  fi
}

build_dex_jar() {
  local out="$1"
  shift
  local tmp
  tmp="$(mktemp -d)"
  trap 'rm -rf "$MODULE_BUILD_TMP"' EXIT
  MODULE_BUILD_TMP="$tmp"
  cp "$@" "$tmp/"
  (
    cd "$tmp"
    "$JAVAC" -source 8 -target 8 $(basename -- "$@") 2>/dev/null
    "$D8" --output . *.class 2>/dev/null
    python3 - "$out" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], 'w') as z:
    z.write('classes.dex', 'classes.dex')
PY
  )
  printf 'built %s\n' "$out"
}

# pack_module_zip <output.zip> <module-dir> <file...>
# Writes the given files (paths relative to module-dir) to a KernelSU/Xposed
# module zip, failing loudly if one is missing.
pack_module_zip() {
  local out="$1" dir="$2"
  shift 2
  python3 - "$out" "$dir" "$@" <<'PY'
import sys, zipfile, os
out, here, files = sys.argv[1], sys.argv[2], sys.argv[3:]
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for rel in files:
        p = os.path.join(here, rel)
        if not os.path.isfile(p):
            raise SystemExit("missing module file: " + p)
        z.write(p, rel)
PY
  printf 'packaged %s\n' "$out"
}

#!/usr/bin/env bash
# Shared helpers for building modules/ (KernelSU and Xposed) dex files.
#
# Sources common to several module builds live in modules/common/. Each
# module's build.sh sources this file, then calls build_dex_jar with its own
# sources. Build scratch goes to build/tmp/modules/ and is removed on exit;
# installable artifacts go to build/out/modules/. Nothing is written inside
# the module directories.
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
#
# pack_module_zip <output.zip> <module-dir> <file...>
#   Each file is "rel" (source <module-dir>/rel) or "rel=>/abs/source".
#
# render_module_prop <source> <dest> <author>
#   Copies a module.prop, replacing the author=<owner> placeholder with author
#   (normally MODULE_AUTHOR). Fails if the placeholder is missing.

MODULES_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODULES_ROOT="$(dirname "$MODULES_LIB_DIR")"
ROOT_DIR="$(dirname "$MODULES_ROOT")"
MODULE_TMP_ROOT="$ROOT_DIR/build/tmp/modules"
OUT_MODULES_ROOT="$ROOT_DIR/build/out/modules"

# Build scratch registered here is removed when the build exits, whether it
# succeeded or failed. Each module adds its own staging directory; build_dex_jar
# adds its per-invocation javac/d8 directory.
_MODULE_CLEANUP_DIRS=()
module_cleanup_add() {
  _MODULE_CLEANUP_DIRS+=("$1")
}
_module_cleanup() {
  local dir
  for dir in ${_MODULE_CLEANUP_DIRS[@]+"${_MODULE_CLEANUP_DIRS[@]}"}; do
    [[ -n "$dir" ]] && rm -rf -- "$dir"
  done
  # Leave no empty scratch directories behind; rmdir keeps concurrent builds safe.
  rmdir -- "$MODULE_TMP_ROOT" 2>/dev/null || true
  rmdir -- "$(dirname "$MODULE_TMP_ROOT")" 2>/dev/null || true
}
trap _module_cleanup EXIT

D8="${D8:-d8}"
JAVAC="${JAVAC:-javac}"
AAPT2="${AAPT2:-aapt2}"
APKSIGNER="${APKSIGNER:-apksigner}"

module_die() { printf '%s: %s\n' "${0##*/}" "$*" >&2; exit 2; }

command -v "$JAVAC" >/dev/null || module_die "javac not found (install a JDK)"
command -v "$D8" >/dev/null || module_die "d8 not found (install Android build-tools and set D8)"
command -v "$AAPT2" >/dev/null || module_die "aapt2 not found (install Android build-tools and set AAPT2)"
command -v "$APKSIGNER" >/dev/null || module_die "apksigner not found (install Android build-tools and set APKSIGNER)"

# module_input_dir <category>
# New build/input/<category> wins; legacy resources/<category> still works.
module_input_dir() {
  local category="$1"
  local new="$ROOT_DIR/build/input/$category"
  local legacy="$ROOT_DIR/resources/$category"
  if [[ -d "$new" ]]; then
    printf '%s\n' "$new"
  else
    printf '%s\n' "$legacy"
  fi
}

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
  mkdir -p "$MODULE_TMP_ROOT"
  local tmp
  tmp="$(mktemp -d "$MODULE_TMP_ROOT/dex-XXXXXX")"
  module_cleanup_add "$tmp"
  cp "$@" "$tmp/"
  (
    cd "$tmp"
    "$JAVAC" -source 8 -target 8 $(basename -- "$@") 2>/dev/null
    "$D8" --output . *.class 2>/dev/null
    python3 - "$out" <<'PY'
import sys, zipfile, os
out = sys.argv[1]
os.makedirs(os.path.dirname(out) or '.', exist_ok=True)
with zipfile.ZipFile(out, 'w') as z:
    z.write('classes.dex', 'classes.dex')
PY
  )
  printf 'built %s\n' "$out"
}

# render_module_prop <source> <dest> <author>
# Copy a module.prop, replacing the author=<owner> placeholder with author.
render_module_prop() {
  local source="$1" dest="$2" author="$3"
  [[ -f "$source" ]] || module_die "module.prop missing: $source"
  [[ -n "$author" ]] || module_die "module author is empty"
  mkdir -p "$(dirname "$dest")"
  python3 - "$source" "$dest" "$author" <<'PY'
import sys

source, dest, author = sys.argv[1:4]
with open(source, encoding="utf-8") as src:
    lines = src.readlines()
out = []
replaced = 0
for line in lines:
    if line.startswith("author=") and line[len("author="):].rstrip("\r\n") == "<owner>":
        line = f"author={author}\n"
        replaced += 1
    out.append(line)
if replaced != 1:
    raise SystemExit(f"{source}: expected one author=<owner> line, found {replaced}")
with open(dest, "w", encoding="utf-8") as dst:
    dst.writelines(out)
PY
}

# pack_module_zip <output.zip> <module-dir> <file...>
# A file is "rel" (source <module-dir>/rel) or "rel=>/abs/source".
pack_module_zip() {
  local out="$1" dir="$2"
  shift 2
  mkdir -p "$(dirname "$out")"
  python3 - "$out" "$dir" "$@" <<'PY'
import sys, zipfile, os
out, here, files = sys.argv[1], sys.argv[2], sys.argv[3:]
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for item in files:
        if '=>' in item:
            rel, source = item.split('=>', 1)
        else:
            rel, source = item, os.path.join(here, item)
        if not os.path.isfile(source):
            raise SystemExit("missing module file: " + source)
        z.write(source, rel)
PY
  printf 'packaged %s\n' "$out"
}

#!/usr/bin/env bash
# Shared helpers for building modules/ (KernelSU and Xposed) dex files.
#
# Sources common to several module builds live in modules/common/. Each
# module's build.sh sources this file and naming.sh, then either calls one of
# the generic builders below with its own metadata/inputs or uses the
# lower-level helpers directly. Build scratch goes to build/tmp/modules/ and is
# removed on exit; installable artifacts go to build/out/modules/. Nothing is
# written inside the module directories.
#
# Usage (from a module build.sh):
#   HERE="$(cd "$(dirname "$0")" && pwd)"
#   source "$HERE/../../../common/build-lib.sh"
#   source "$HERE/../../../common/naming.sh"
#   build_xposed_module "$HERE" EntryFix "Manifest label" scope...
#   render_kernelsu_service "$STAGE_DIR/service.sh" --label ... --class-name ... --file ...
#   package_kernelsu_module "$HERE" "$STAGE_DIR" "$OUT_DIR" "$@" rel=>src...
#
# build_xposed_module <module-dir> <entry-class> <label> <scope>...
#   Builds one Xposed APK: compiles hook/<entry-class>.java plus the libxposed
#   stubs and optional <module-dir>/stubs/ sources, dexes only the hook
#   classes, writes the Xposed metadata and binary manifest, signs with the
#   gsi-adapt keystore and copies the APK to build/out/modules/xposed/. The
#   manifest description is read from module.prop; the feature name and output
#   prefix come from the module directory and MODEL_SEGMENT.
#
# render_kernelsu_service <dest> --label <label> --class-name <class> --file <rel>...
#   [--log-max-kb <n>] [--wait-path <path> --wait-seconds <n>] [--restore <path=value>]...
#   Renders modules/common/templates/kernelsu-service.sh.in into <dest> with
#   executable permissions. --file is repeatable and also forms CLASSPATH.
#   --restore is repeatable and applied in order on start and exit.
#
# package_kernelsu_module <module-dir> <stage-dir> <out-dir> [--no-zip] [file...]
#   Renders module.prop, computes the version, and packs module.prop,
#   staged service.sh (from render_kernelsu_service), README.md and any extra
#   "rel=>source" files into an installable KernelSU zip under <out-dir>. With
#   --no-zip it returns after staging.
#
# Lower-level helpers:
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

# build_xposed_module <module-dir> <entry-class> <label> <scope>...
# Build a libxposed API 102 module APK from the module directory. Requires
# naming.sh to be sourced first (xposed_package and MODEL_SEGMENT).
build_xposed_module() {
  (($# >= 4)) ||
    module_die "build_xposed_module <module-dir> <entry-class> <label> <scope>... needs at least one scope"
  local module_dir="$1" entry_name="$2" label="$3"
  shift 3
  local -a scopes=("$@")

  declare -F xposed_package >/dev/null || module_die "naming.sh not sourced"
  [[ -n "${MODEL_SEGMENT:-}" ]] || module_die "naming.sh not sourced"

  local feature="${module_dir%/}"
  feature="${feature##*/}"
  local stem="${MODEL_SEGMENT}-${feature}"
  local package_name entry_class hook_source
  package_name="$(xposed_package "$feature")"
  entry_class="$package_name.$entry_name"
  hook_source="$module_dir/hook/$entry_name.java"
  [[ -f "$hook_source" ]] || module_die "hook source missing: $hook_source"
  # Java requires a literal package declaration; fail early if it drifts from
  # the git-derived namespace instead of shipping an APK with a mismatched
  # entry class.
  grep -q "^package ${package_name};$" "$hook_source" ||
    module_die "Java package does not match $package_name"

  local xposed_stubs="$MODULES_ROOT/common/libxposed-api-stubs"
  [[ -d "$xposed_stubs" ]] ||
    module_die "libxposed API stubs missing: $xposed_stubs"
  local framework_res="${FRAMEWORK_RES:-$(module_input_dir gsi-adapt)/framework-res.apk}"
  [[ -f "$framework_res" ]] ||
    module_die "framework-res.apk missing: $framework_res (run dev/prepare-inputs.sh)"

  # Reuse the gsi-adapt self-signed keystore (outside the repo, never committed).
  local keystore="${XPOSED_KEYSTORE:-${XDG_CONFIG_HOME:-$HOME/.config}/iqoo-vivo-fastboot/gsi-adapt.p12}"
  local keypass="${keystore}.pass"
  [[ -f "$keystore" && -f "$keypass" ]] ||
    module_die "signing keystore missing: $keystore (generate via tools/gsi-adapt first)"

  local build_dir="$MODULE_TMP_ROOT/$stem"
  module_cleanup_add "$build_dir"
  mkdir -p "$build_dir"

  render_module_prop "$module_dir/module.prop" "$build_dir/module.prop" "$MODULE_AUTHOR"
  local version version_code
  version="$(sed -n 's/^version=//p' "$build_dir/module.prop" | head -1)"
  version_code="$(sed -n 's/^versionCode=//p' "$build_dir/module.prop" | head -1)"
  [[ -n "$version" && -n "$version_code" ]] ||
    module_die "version/versionCode missing in $module_dir/module.prop"

  rm -rf "$build_dir/classes" "$build_dir/apk" "$build_dir/res"
  mkdir -p "$build_dir/classes" "$build_dir/apk/META-INF/xposed" \
    "$build_dir/res/values"

  # --- compile hook only (stubs are javac classpath, never dexed) ----------------
  local -a stub_roots=("$xposed_stubs")
  if [[ -d "$module_dir/stubs" ]]; then
    stub_roots+=("$module_dir/stubs")
  fi
  local hook_pkg_dir="${package_name//.//}"
  local -a hook_sources=()
  mapfile -t hook_sources < <(find "$module_dir/hook" -name '*.java' | sort)
  local -a stub_sources=()
  mapfile -t stub_sources < <(find "${stub_roots[@]}" -name '*.java' | sort)
  local -a javac_sources=("${hook_sources[@]}")
  if ((${#stub_sources[@]})); then
    javac_sources+=("${stub_sources[@]}")
  fi
  (
    cd "$build_dir" || exit 1
    "$JAVAC" -source 8 -target 8 -nowarn "${javac_sources[@]}" -d classes
    # Only the hook package classes go into the dex. Never bundle
    # io.github.libxposed or any android.* compile-time stubs.
    mapfile -t hook_classes < <(find "classes/$hook_pkg_dir" -name '*.class' | sort)
    [[ ${#hook_classes[@]} -gt 0 ]] ||
      module_die "javac failed: no ${entry_name} classes"
    "$D8" --min-api 26 --output "$build_dir/apk" "${hook_classes[@]}"
  )

  # --- Xposed metadata, resources and manifest source --------------------------
  # The manager reads android:description via loadDescription(); a literal is
  # not allowed, so it must come from a string resource. The label differs
  # from module.prop name for some modules, hence the explicit argument.
  python3 - "$build_dir/module.prop" "$build_dir/apk" \
    "$build_dir/res/values/strings.xml" \
    "$package_name" "$entry_class" "$label" "${scopes[@]}" <<'PY'
import os
import sys
from xml.sax.saxutils import escape

module_prop, apk_dir, strings_xml = sys.argv[1:4]
package, entry_class, label = sys.argv[4:7]
scopes = sys.argv[7:]

with open(module_prop, encoding="utf-8") as src:
    prop_lines = src.readlines()
props = {}
for line in prop_lines:
    key, sep, value = line.partition("=")
    if sep:
        props[key] = value.rstrip("\r\n")
for key in ("name", "description"):
    if not props.get(key):
        raise SystemExit(f"{module_prop}: missing {key}")

with open(os.path.join(apk_dir, "META-INF/xposed/java_init.list"), "w", encoding="utf-8") as out:
    out.write(entry_class + "\n")
with open(os.path.join(apk_dir, "META-INF/xposed/module.prop"), "w", encoding="utf-8") as out:
    kept = [line for line in prop_lines if not line.startswith("versionCode=")]
    out.writelines(kept)
    if kept and not kept[-1].endswith("\n"):
        out.write("\n")
    out.write("minApiVersion=101\ntargetApiVersion=102\nstaticScope=true\n")
with open(os.path.join(apk_dir, "META-INF/xposed/scope.list"), "w", encoding="utf-8") as out:
    out.write("\n".join(scopes) + "\n")

with open(strings_xml, "w", encoding="utf-8") as out:
    out.write(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<resources>\n"
        f'    <string name="module_desc">{escape(props["description"])}</string>\n'
        "</resources>\n"
    )

attr_escape = {'"': "&quot;"}
manifest = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<manifest xmlns:android="http://schemas.android.com/apk/res/android"\n'
    f'    package="{escape(package, attr_escape)}">\n'
    '    <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="35" />\n'
    f'    <application android:label="{escape(label, attr_escape)}"\n'
    '        android:description="@string/module_desc" />\n'
    "</manifest>\n"
)
with open(os.path.join(apk_dir, "AndroidManifest.xml.src"), "w", encoding="utf-8") as out:
    out.write(manifest)
PY

  "$AAPT2" compile --dir "$build_dir/res" -o "$build_dir/res.zip"
  local base_apk="$build_dir/base.apk"
  "$AAPT2" link \
    --manifest "$build_dir/apk/AndroidManifest.xml.src" \
    -I "$framework_res" \
    --min-sdk-version 26 --target-sdk-version 35 \
    --version-code "$version_code" --version-name "$version" \
    -o "$base_apk" \
    "$build_dir/res.zip" \
    >/dev/null

  # Start from the aapt2 base APK and append dex + Xposed metadata.
  local unsigned_apk="$build_dir/unsigned.apk"
  local apk="$build_dir/$stem-${version}.apk"
  local out_apk="$OUT_MODULES_ROOT/xposed/$stem-${version}.apk"
  python3 - "$unsigned_apk" "$base_apk" "$build_dir/apk" <<'PY'
import sys, zipfile, os
out, base, apk = sys.argv[1], sys.argv[2], sys.argv[3]
extra = [
    'classes.dex',
    'META-INF/xposed/java_init.list',
    'META-INF/xposed/module.prop',
    'META-INF/xposed/scope.list',
]
with zipfile.ZipFile(base) as src, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for info in src.infolist():
        z.writestr(info, src.read(info.filename))
    for name in extra:
        p = os.path.join(apk, name)
        z.write(p, name)
PY

  # Sign so PackageManager accepts the APK.
  apksigner_sign sign \
    --ks "$keystore" \
    --ks-pass "file:$keypass" \
    --out "$apk" \
    "$unsigned_apk" >/dev/null

  mkdir -p "$(dirname "$out_apk")"
  cp "$apk" "$out_apk"
  printf 'built %s\n' "$out_apk"
}

# render_kernelsu_service <dest> [options...]
# Render the shared KernelSU service supervisor template for one module.
render_kernelsu_service() {
  (($# >= 1)) || module_die "render_kernelsu_service <dest> [options...]"
  local dest="$1"
  shift
  local -a args=(--output "$dest")
  while (($#)); do
    case "$1" in
    --label | --class-name | --file | --log-max-kb | --wait-path | --wait-seconds | --restore)
      (($# >= 2)) || module_die "render_kernelsu_service: $1 needs a value"
      args+=("$1" "$2")
      shift 2
      ;;
    *)
      module_die "render_kernelsu_service: unknown argument: $1"
      ;;
    esac
  done
  python3 "$MODULES_ROOT/common/render_service.py" "${args[@]}"
}

# package_kernelsu_module <module-dir> <stage-dir> <out-dir> [--no-zip] [file...]
# Package an already-staged KernelSU module zip; files are "rel=>source".
package_kernelsu_module() {
  (($# >= 3)) ||
    module_die "package_kernelsu_module <module-dir> <stage-dir> <out-dir> [--no-zip] [file...]"
  local module_dir="$1" stage_dir="$2" out_dir="$3"
  shift 3
  [[ -n "${MODEL_SEGMENT:-}" ]] || module_die "naming.sh not sourced"

  local no_zip=0
  local -a extra=()
  local arg
  for arg in "$@"; do
    case "$arg" in
      --no-zip) no_zip=1 ;;
      -*) module_die "unknown option: $arg" ;;
      *) extra+=("$arg") ;;
    esac
  done
  if [[ "$no_zip" -eq 1 ]]; then
    return 0
  fi

  local feature="${module_dir%/}"
  feature="${feature##*/}"
  local stem="${MODEL_SEGMENT}-${feature}"
  local version
  version="$(sed -n 's/^version=//p' "$module_dir/module.prop" | head -1)"
  [[ -n "$version" ]] || module_die "version missing in $module_dir/module.prop"
  [[ -f "$stage_dir/service.sh" ]] ||
    module_die "staged service.sh missing: $stage_dir/service.sh (call render_kernelsu_service first)"
  render_module_prop "$module_dir/module.prop" "$stage_dir/module.prop" "$MODULE_AUTHOR"

  mkdir -p "$out_dir"
  local zip="$out_dir/$stem-${version}.zip"
  pack_module_zip "$zip" "$module_dir" \
    "module.prop=>$stage_dir/module.prop" \
    "service.sh=>$stage_dir/service.sh" README.md \
    ${extra[@]+"${extra[@]}"}
  printf '  install via KernelSU Manager -> Install from storage\n'
}

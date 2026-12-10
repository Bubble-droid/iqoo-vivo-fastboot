#!/usr/bin/env bash
# Build the PD2172F automatic brightness fix Xposed module.
#
# The hook is compiled against the compile-time stubs in
# modules/common/xposed-api-stubs/ (same namespace de.robv.android.xposed the
# framework provides at runtime), so the build is fully offline and needs no
# Android SDK.
#
# The result is an installable KernelSU module zip containing an Xposed
# module APK (assets/xposed_init + classes.dex) that Vector loads into
# system_server. After installing, enable the module in Vector and set its
# scope to Android System (system_server).
#
# Usage:
#   modules/xposed/pd2172f-brightness/build.sh           # build apk + zip
#   modules/xposed/pd2172f-brightness/build.sh --no-zip  # build apk only

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BUILD_DIR="$HERE/build"
mkdir -p "$BUILD_DIR"

source "$HERE/../../common/build-lib.sh"

XPOSED_STUBS="$MODULES_ROOT/common/xposed-api-stubs"
[[ -d "$XPOSED_STUBS" ]] ||
  module_die "Xposed API stubs missing: $XPOSED_STUBS"

VERSION="$(sed -n 's/^version=//p' "$HERE/module.prop" | head -1)"
APK="$BUILD_DIR/pd2172f-brightness-${VERSION}.apk"

rm -rf "$BUILD_DIR/classes" "$BUILD_DIR/apk"
mkdir -p "$BUILD_DIR/classes" "$BUILD_DIR/apk/assets"

# --- compile hook + API stubs -------------------------------------------------
(
  cd "$BUILD_DIR"
  mapfile -t STUB_SOURCES < <(find "$XPOSED_STUBS" -name '*.java' | sort)
  "$JAVAC" -source 8 -target 8 -nowarn \
    "$HERE/hook/BrightnessFix.java" \
    "${STUB_SOURCES[@]}" \
    -d classes
  [[ -f classes/BrightnessFix.class ]] || module_die "javac failed: BrightnessFix.class missing"
)

# --- dex + apk ----------------------------------------------------------------
mkdir -p "$BUILD_DIR/apk"
"$D8" --min-api 26 --output "$BUILD_DIR/apk" \
  $(find "$BUILD_DIR/classes" -name '*.class')

cat >"$BUILD_DIR/apk/AndroidManifest.xml" <<XML
<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="dev.pd2172f.brightnessfix" android:versionCode="1" android:versionName="$VERSION">
</manifest>
XML
printf 'BrightnessFix\n' >"$BUILD_DIR/apk/assets/xposed_init"

python3 - "$APK" "$BUILD_DIR/apk" <<'PY'
import sys, zipfile, os
out, apk = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for base, _, names in os.walk(apk):
        for n in names:
            p = os.path.join(base, n)
            z.write(p, os.path.relpath(p, apk))
PY
printf 'built %s\n' "$APK"

# --- package installable KernelSU module zip ----------------------------------
NO_ZIP=0
for a in "$@"; do
  case "$a" in
    --no-zip) NO_ZIP=1 ;;
  esac
done

if [ "$NO_ZIP" -eq 0 ]; then
  OUT_DIR="$ROOT_DIR/.agents/resources/brightness-fix"
  mkdir -p "$OUT_DIR"
  ZIP="$OUT_DIR/pd2172f-brightness-${VERSION}.zip"
  rm -rf "$BUILD_DIR/mod"
  mkdir -p "$BUILD_DIR/mod"
  cp "$APK" "$BUILD_DIR/mod/module.apk"
  cp "$HERE/module.prop" "$HERE/customize.sh" "$BUILD_DIR/mod/"
  pack_module_zip "$ZIP" "$BUILD_DIR/mod" \
    module.apk module.prop customize.sh
  printf '  install via KernelSU Manager -> Install from storage\n'
fi

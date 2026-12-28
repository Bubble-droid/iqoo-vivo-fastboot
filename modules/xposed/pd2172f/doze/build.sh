#!/usr/bin/env bash
# Build the PD2172F doze / AOD / screen-off UDFPS behavior fix Xposed module
# (libxposed API 102).
#
# The output is a standard, directly installable Xposed module APK using the
# modern (API 101+) entry mechanism:
#   - META-INF/xposed/java_init.list -> entry class extending XposedModule
#   - META-INF/xposed/module.prop    -> minApiVersion / targetApiVersion / staticScope
#   - META-INF/xposed/scope.list     -> recommended scope (com.android.systemui)
#   - binary AndroidManifest.xml with xposeddescription for the manager
#   - classes.dex contains only the hook; libxposed API comes from the framework
#
# The hook is compiled against the compile-time stubs in
# modules/common/libxposed-api-stubs/, so the build is fully offline and needs
# no Android SDK. aapt2 links the manifest against framework-res.apk extracted
# from the GSI by prepare-inputs.sh.
#
# Install with `adb install -r <apk>`, then enable the module in Vector with
# scope com.android.systemui.
#
# Usage:
#   modules/xposed/pd2172f/doze/build.sh

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

source "$HERE/../../../common/build-lib.sh"
source "$HERE/../../../common/naming.sh"

XPOSED_PACKAGE="$(xposed_package doze)"
ENTRY_CLASS="$XPOSED_PACKAGE.DozeFix"
# Java requires a literal package declaration; fail early if it drifts from the
# git-derived namespace instead of shipping an APK with a mismatched entry class.
grep -q "^package ${XPOSED_PACKAGE};$" "$HERE/hook/DozeFix.java" ||
  module_die "Java package does not match $XPOSED_PACKAGE"

BUILD_DIR="$MODULE_TMP_ROOT/pd2172f-doze"
module_cleanup_add "$BUILD_DIR"
mkdir -p "$BUILD_DIR"

XPOSED_STUBS="$MODULES_ROOT/common/libxposed-api-stubs"
[[ -d "$XPOSED_STUBS" ]] ||
  module_die "libxposed API stubs missing: $XPOSED_STUBS"
FRAMEWORK_RES="${FRAMEWORK_RES:-$(module_input_dir gsi-adapt)/framework-res.apk}"
[[ -f "$FRAMEWORK_RES" ]] ||
  module_die "framework-res.apk missing: $FRAMEWORK_RES (run dev/prepare-inputs.sh)"

render_module_prop "$HERE/module.prop" "$BUILD_DIR/module.prop" "$MODULE_AUTHOR"
VERSION="$(sed -n 's/^version=//p' "$BUILD_DIR/module.prop" | head -1)"
VERSION_CODE="$(sed -n 's/^versionCode=//p' "$BUILD_DIR/module.prop" | head -1)"
APK="$BUILD_DIR/pd2172f-doze-${VERSION}.apk"
OUT_APK="$OUT_MODULES_ROOT/xposed/pd2172f-doze-${VERSION}.apk"
UNSIGNED_APK="$BUILD_DIR/unsigned.apk"

# Reuse the gsi-adapt self-signed keystore (outside the repo, never committed).
KEYSTORE="${XPOSED_KEYSTORE:-${XDG_CONFIG_HOME:-$HOME/.config}/iqoo-vivo-fastboot/gsi-adapt.p12}"
KEYPASS="${KEYSTORE}.pass"
[[ -f "$KEYSTORE" && -f "$KEYPASS" ]] ||
  module_die "signing keystore missing: $KEYSTORE (generate via tools/gsi-adapt first)"

rm -rf "$BUILD_DIR/classes" "$BUILD_DIR/apk" "$BUILD_DIR/res"
mkdir -p "$BUILD_DIR/classes" "$BUILD_DIR/apk/assets" \
  "$BUILD_DIR/apk/META-INF/xposed" "$BUILD_DIR/res/values"

# --- compile hook only (stubs are javac classpath, never dexed) ---------------
(
  cd "$BUILD_DIR"
  mapfile -t STUB_SOURCES < <(find "$XPOSED_STUBS" -name '*.java' | sort)
  # android.hardware.* compile-time stubs let the hook extend the abstract
  # TriggerEventListener; they are not matched by DozeFix*.class and are never
  # dexed, so the runtime resolves the real framework classes.
  mapfile -t ANDROID_STUB_SOURCES < <(find "$HERE/stubs" -name '*.java' | sort)
  "$JAVAC" -source 8 -target 8 -nowarn \
    "$HERE/hook/DozeFix.java" \
    "${STUB_SOURCES[@]}" \
    "${ANDROID_STUB_SOURCES[@]}" \
    -d classes
  # Only the hook classes go into the dex. Never bundle io.github.libxposed.
  mapfile -t HOOK_CLASSES < <(find classes -name 'DozeFix*.class' | sort)
  [[ ${#HOOK_CLASSES[@]} -gt 0 ]] || module_die "javac failed: no DozeFix classes"
  "$D8" --min-api 26 --output "$BUILD_DIR/apk" "${HOOK_CLASSES[@]}"
)

# --- modern Xposed module metadata -------------------------------------------
printf '%s\n' "$ENTRY_CLASS" \
  >"$BUILD_DIR/apk/META-INF/xposed/java_init.list"
grep -v '^versionCode=' "$BUILD_DIR/module.prop" \
  >"$BUILD_DIR/apk/META-INF/xposed/module.prop"
cat >>"$BUILD_DIR/apk/META-INF/xposed/module.prop" <<PROP
minApiVersion=101
targetApiVersion=102
staticScope=true
PROP
printf 'com.android.systemui\n' >"$BUILD_DIR/apk/META-INF/xposed/scope.list"

# --- manifest: binary XML with a real description string resource ------------
# The manager reads android:description via loadDescription(); a literal is not
# allowed and @android:string/unknownName would literally show "unknown".
cat >"$BUILD_DIR/res/values/strings.xml" <<XML
<?xml version="1.0" encoding="utf-8"?>
<resources>
    <string name="module_desc">Shows the screen-off fingerprint icon and AOD at a fixed brightness briefly after raise or motion, then turns the screen fully off while keeping double-tap to wake and pocket detection.</string>
</resources>
XML
"$AAPT2" compile --dir "$BUILD_DIR/res" -o "$BUILD_DIR/res.zip"
cat >"$BUILD_DIR/apk/AndroidManifest.xml.src" <<XML
<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="$XPOSED_PACKAGE">
    <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="35" />
    <application android:label="PD2172F Doze Fix"
        android:description="@string/module_desc" />
</manifest>
XML
BASE_APK="$BUILD_DIR/base.apk"
"$AAPT2" link \
  --manifest "$BUILD_DIR/apk/AndroidManifest.xml.src" \
  -I "$FRAMEWORK_RES" \
  --min-sdk-version 26 --target-sdk-version 35 \
  --version-code "$VERSION_CODE" --version-name "$VERSION" \
  -o "$BASE_APK" \
  "$BUILD_DIR/res.zip" \
  >/dev/null

# Start from the aapt2 base APK and append dex + Xposed metadata.
python3 - "$UNSIGNED_APK" "$BASE_APK" "$BUILD_DIR/apk" <<'PY'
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
  --ks "$KEYSTORE" \
  --ks-pass "file:$KEYPASS" \
  --out "$APK" \
  "$UNSIGNED_APK" >/dev/null

mkdir -p "$(dirname "$OUT_APK")"
cp "$APK" "$OUT_APK"
printf 'built %s\n' "$OUT_APK"

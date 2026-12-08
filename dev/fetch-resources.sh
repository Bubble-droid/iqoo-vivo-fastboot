#!/usr/bin/env bash

# Fetch the build-time inputs of tools/gsi-adapt and tools/recovery-patch.
#
# Everything that can be derived from the two baselines is extracted here and
# verified; only inputs that cannot be derived are downloaded from the
# `resources` release. Device-specific files stay in .agents/resources/, which
# is git-ignored: persistent sources are symlinked, derived files are real.
#
# Override any path from the environment. Nothing is written outside
# .agents/resources/.
#
#   ./dev/fetch-resources.sh              # extract what is missing
#   ./dev/fetch-resources.sh --force      # re-extract everything
#   ./dev/fetch-resources.sh --check      # verify only, never write

set -euo pipefail

ROOT_DIR="$(git rev-parse --show-toplevel)"
cd "$ROOT_DIR"

OTA_DIR="${OTA_DIR:-.android/firmwares/update-full}"
OTA_PACKAGE="${OTA_PACKAGE:-PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full}"
GSI_DIR="${GSI_DIR:-.android/gsi/cr-droid}"
GSI_IMAGE="${GSI_IMAGE:-$GSI_DIR/crDroid-13.1-GSI_treble_arm64-ab-GAPPS-20261202.img}"

RESOURCES_DIR="${RESOURCES_DIR:-.agents/resources}"
ADAPT_DIR="$RESOURCES_DIR/gsi-adapt"
RECOVERY_RES_DIR="$RESOURCES_DIR/recovery-patch"

# Persistent copies live under .android/ (outside the repository); the files
# below are only symlinked from there.
PERSIST_DIR="${PERSIST_DIR:-.android/recovery}"
DONOR_SOURCE="${DONOR_SOURCE:-$PERSIST_DIR/recovery-taro-20260906.img}"
HAPTIC_SOURCE="${HAPTIC_SOURCE:-$PERSIST_DIR/aw8697_haptic.bin}"

# The only input that is device independent but cannot be derived from the
# baselines: the Qualcomm IMS stack that TrebleApp downloads. It is published
# as a release asset.
IMS_RELEASE_TAG="${IMS_RELEASE_TAG:-resources-v1}"
IMS_APK_NAME="${IMS_APK_NAME:-org.codeaurora.ims.apk}"
IMS_APK="${IMS_APK:-$ADAPT_DIR/$IMS_APK_NAME}"

DEVICE_PROPS="${DEVICE_PROPS:-$ADAPT_DIR/props-pd2172f-a17.txt}"

FORCE=0
CHECK_ONLY=0
for arg in "$@"; do
  case "$arg" in
  -f | --force) FORCE=1 ;;
  -n | --check) CHECK_ONLY=1 ;;
  -h | --help)
    sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  *)
    printf 'fetch-resources: unknown argument %s\n' "$arg" >&2
    exit 2
    ;;
  esac
done

say() { printf '%s\n' "$*"; }
die() {
  printf 'fetch-resources: %s\n' "$*" >&2
  exit 1
}

need() {
  command -v "$1" >/dev/null 2>&1 || die "$1 not found in PATH"
}

sha256_of() { sha256sum "$1" | cut -d' ' -f1; }

# True when the file is present, non-empty and (unless --force) reusable.
ready() {
  [[ -s "$1" ]] && ((!FORCE))
}

prepare_dirs() {
  mkdir -p "$ADAPT_DIR" "$RECOVERY_RES_DIR"
}

# --- baseline extraction -----------------------------------------------------

# Print "ext4" or "erofs" for an image file.
image_fs() {
  python3 - "$1" <<'PY'
import struct, sys
with open(sys.argv[1], "rb") as handle:
    head = handle.read(4096)
if len(head) >= 1082 and struct.unpack_from("<H", head, 1080)[0] == 0xEF53:
    print("ext4")
elif len(head) >= 1028 and struct.unpack_from("<I", head, 1024)[0] == 0xE0F5E1E2:
    print("erofs")
else:
    print("unknown")
PY
}

extract_from_image() {
  local image="$1" inner="$2" out="$3"
  local kind
  kind="$(image_fs "$image")"
  case "$kind" in
  ext4)
    need debugfs
    rm -f "$out"
    debugfs -R "dump $inner $out" "$image" >/dev/null 2>&1 || true
    ;;
  erofs)
    need dump.erofs
    dump.erofs --cat --path="$inner" "$image" >"$out"
    ;;
  *)
    die "$image: unknown filesystem, cannot extract $inner"
    ;;
  esac
  [[ -s "$out" ]] || die "$image: $inner not found or empty"
}

fetch_framework_res() {
  local out="$ADAPT_DIR/framework-res.apk"
  if ready "$out"; then
    say "framework-res.apk: present"
    return
  fi
  [[ -f "$GSI_IMAGE" ]] || die "GSI image not found: $GSI_IMAGE"
  ((CHECK_ONLY)) && die "framework-res.apk missing: $out"
  say "framework-res.apk: extracting from $GSI_IMAGE"
  extract_from_image "$GSI_IMAGE" /system/framework/framework-res.apk "$out"
  say "  sha256 $(sha256_of "$out")"
}

# The stock recovery is already a plain file inside the OTA; link it instead of
# copying ~100 MB.
link_stock_recovery() {
  local source="$OTA_DIR/$OTA_PACKAGE/firmware-update/recovery.img"
  local out="$RECOVERY_RES_DIR/recovery-stock.img"
  [[ -f "$source" ]] || die "stock recovery not found: $source"
  if [[ -L "$out" && "$(readlink -f "$out")" == "$(readlink -f "$source")" ]]; then
    say "recovery-stock.img: linked"
    return
  fi
  ((CHECK_ONLY)) && die "recovery-stock.img missing: $out"
  rm -f "$out"
  ln -s "$(realpath --relative-to="$RECOVERY_RES_DIR" "$source")" "$out"
  say "recovery-stock.img: linked to $source"
}

link_from_persist() {
  local source="$1" out="$2" label="$3"
  [[ -e "$source" ]] || die "$label not found: $source"
  if [[ -L "$out" && "$(readlink -f "$out")" == "$(readlink -f "$source")" ]]; then
    say "$label: linked"
    return
  fi
  ((CHECK_ONLY)) && die "$label missing: $out"
  rm -f "$out"
  ln -s "$(realpath --relative-to="$(dirname "$out")" "$source")" "$out"
  say "$label: linked to $source"
}

# --- device properties -------------------------------------------------------

# Replace values that identify one physical device, so the snapshot can be
# shared. Everything gsi-adapt and recovery-patch match on is kept.
#   sanitize_props adb  OUTPUT          # capture from the running device
#   sanitize_props FILE OUTPUT          # sanitise an existing snapshot
sanitize_props() {
  local source="$1" output="$2"
  python3 - "$source" "$output" <<'PY'
import re
import subprocess
import sys

SENSITIVE = {
    "ro.boot.serialno",
    "ro.serialno",
    "ro.build.uuid",
    "ro.product.build.uuid",
    "ro.system.build.uuid",
    "ro.system_ext.build.uuid",
    "ro.vendor.build.uuid",
    "ro.odm.build.uuid",
    "ro.boot.vbmeta.device",
    "ro.boot.vbmeta.digest",
    "gsm.sim.operator.alpha",
    "gsm.sim.operator.numeric",
    "gsm.sim.operator.iso-country",
    "gsm.sim.state",
}

line_re = re.compile(r"^\[(?P<key>[^\]]+)\]:\s*\[(?P<value>.*)\]\s*$")

if sys.argv[1] == "adb":
    result = subprocess.run(
        ["adb", "shell", "getprop"], capture_output=True, text=True
    )
    if result.returncode != 0:
        sys.stderr.write(result.stderr)
        sys.exit(result.returncode)
    text = result.stdout
else:
    with open(sys.argv[1], encoding="utf-8", errors="replace") as src:
        text = src.read()

out = []
for line in text.splitlines():
    match = line_re.match(line)
    if match and match.group("key") in SENSITIVE:
        out.append(f"[{match.group('key')}]: []")
    else:
        out.append(line)

with open(sys.argv[2], "w", encoding="utf-8") as dst:
    dst.write("\n".join(out) + "\n")
PY
}

fetch_device_props() {
  if ready "$DEVICE_PROPS"; then
    say "device props: present"
    return
  fi
  ((CHECK_ONLY)) && die "device props missing: $DEVICE_PROPS"
  need adb
  say "device props: reading from adb"
  sanitize_props adb "$DEVICE_PROPS"
  say "  wrote $DEVICE_PROPS (serial number and SIM identity removed)"
}

# recovery-patch needs the snapshot taken inside recovery, which cannot be
# recaptured without booting it again. Sanitise the persistent copy instead.
fetch_recovery_props() {
  local source="${RECOVERY_PROPS_SOURCE:-$PERSIST_DIR/props-pd2172-a15.txt}"
  local out="$RECOVERY_RES_DIR/props-pd2172-a15.txt"
  if ready "$out"; then
    say "recovery props: present"
    return
  fi
  [[ -f "$source" ]] || die "recovery props not found: $source"
  ((CHECK_ONLY)) && die "recovery props missing: $out"
  say "recovery props: sanitising $source"
  sanitize_props "$source" "$out"
  say "  wrote $out (serial number and SIM identity removed)"
}

# --- release asset -----------------------------------------------------------

fetch_ims_apk() {
  if ready "$IMS_APK"; then
    say "IMS APK: present"
    return
  fi
  ((CHECK_ONLY)) && die "IMS APK missing: $IMS_APK"
  need gh
  say "IMS APK: downloading $IMS_RELEASE_TAG/$IMS_APK_NAME"
  gh release download "$IMS_RELEASE_TAG" \
    --pattern "$IMS_APK_NAME" \
    --dir "$ADAPT_DIR" \
    --clobber
  [[ -s "$IMS_APK" ]] || die "download failed: $IMS_APK"
  say "  sha256 $(sha256_of "$IMS_APK")"
}

# --- reporting ---------------------------------------------------------------

summary() {
  say ""
  say "inputs under $RESOURCES_DIR:"
  local path
  for path in \
    "$ADAPT_DIR/framework-res.apk" \
    "$ADAPT_DIR/$IMS_APK_NAME" \
    "$DEVICE_PROPS" \
    "$RECOVERY_RES_DIR/recovery-stock.img" \
    "$RECOVERY_RES_DIR/recovery-taro-20260906.img" \
    "$RECOVERY_RES_DIR/aw8697_haptic.bin"; do
    if [[ -s "$path" ]]; then
      say "  ok      $path"
    elif [[ -L "$path" && -e "$path" ]]; then
      say "  ok      $path"
    else
      say "  MISSING $path"
    fi
  done
}

prepare_dirs
fetch_framework_res
link_stock_recovery
link_from_persist "$DONOR_SOURCE" "$RECOVERY_RES_DIR/recovery-taro-20260906.img" "donor TWRP"
link_from_persist "$HAPTIC_SOURCE" "$RECOVERY_RES_DIR/aw8697_haptic.bin" "haptic firmware"
fetch_device_props
fetch_recovery_props
fetch_ims_apk
summary

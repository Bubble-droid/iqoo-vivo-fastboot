#!/usr/bin/env bash

# Prepare the build-time inputs of tools/gsi-adapt, tools/recovery-patch and
# tools/boot-patch.
#
# Everything that can be derived from the two baselines is derived or
# synthesised here; only the assets that cannot be derived are downloaded from
# the `build-inputs` release. Inputs are written to build/input/, which is
# git-ignored, and verified against pinned sha256 values.
#
# The device property snapshots are synthesised from the OTA vendor partition
# and the GSI, so a build works without a connected phone. Pass --from-device
# to read the full `getprop` of the attached device instead.
#
# Override any path from the environment. Scratch files live under
# build/tmp/prepare-inputs/ and are removed on exit.
#
#   ./dev/prepare-inputs.sh                # derive what is missing
#   ./dev/prepare-inputs.sh --from-device  # capture props from adb
#   ./dev/prepare-inputs.sh --force        # re-derive everything
#   ./dev/prepare-inputs.sh --check        # verify only, never write

set -euo pipefail

ROOT_DIR="$(git rev-parse --show-toplevel)"
cd "$ROOT_DIR"

# Legacy `.android` is still accepted when the new location is not present.
ANDROID_INPUT_DIR="build/input/android"
if [[ ! -e "$ANDROID_INPUT_DIR" && -e .android ]]; then
  ANDROID_INPUT_DIR=".android"
fi
OTA_DIR="${OTA_DIR:-$ANDROID_INPUT_DIR/firmwares/update-full}"
OTA_PACKAGE="${OTA_PACKAGE:-PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full}"
OTA_PATH="$OTA_DIR/$OTA_PACKAGE"
GSI_DIR="${GSI_DIR:-$ANDROID_INPUT_DIR/gsi/cr-droid}"
GSI_IMAGE="${GSI_IMAGE:-$GSI_DIR/crDroid-13.1-GSI_treble_arm64-ab-GAPPS-20261202.img}"

# RESOURCES_DIR is kept as a compatibility override for the input root.
INPUT_DIR="${INPUT_DIR:-${RESOURCES_DIR:-build/input}}"
RESOURCES_DIR="$INPUT_DIR"
ADAPT_DIR="$RESOURCES_DIR/gsi-adapt"
RECOVERY_RES_DIR="$RESOURCES_DIR/recovery-patch"
BOOT_PATCH_DIR="$RESOURCES_DIR/boot-patch"
FONT_DIR="$RESOURCES_DIR/font-patch"
UDFPS_TOP_DIR="$RESOURCES_DIR/udfps-fix"

# Scratch directories are category-separated under build/tmp/.
TMP_ROOT="${TMP_DIR:-build/tmp}"
PREPARE_TMP_DIR="$TMP_ROOT/prepare-inputs"

# Assets published as the single `build-inputs` archive. They are device
# independent but cannot be derived from the OTA or the GSI, so they are
# downloaded from a tarball rooted at the project directory.
RELEASE_TAG="${RELEASE_TAG:-build-inputs}"
RELEASE_ARCHIVE_NAME="${RELEASE_ARCHIVE_NAME:-build-inputs.tar.gz}"
IMS_APK_NAME="${IMS_APK_NAME:-org.codeaurora.ims.apk}"
DONOR_NAME="${DONOR_NAME:-recovery-taro-20260906.img}"
FONT_NAME="${FONT_NAME:-porsche-none.ttf}"
# Stock FingerprintUI dex for the UDFPS fix module. The asset name is stable;
# FPUI_BASE records the firmware it was extracted from (see release notes).
# A firmware major upgrade needs a freshly extracted dex, a replaced asset and
# a new FPUI_SHA256.
FPUI_BASE="${FPUI_BASE:-PD2172F_EX_A_15.3.19.0.W30.V000L1}"
FPUI_NAME="${FPUI_NAME:-fpui-dex-pd2172f-a15.dex}"
# KernelSU LKM assets for boot-patch. The module name encodes the KMI; another
# KMI needs a different asset (pass --ksu-module explicitly in that case).
KSUINIT_NAME="${KSUINIT_NAME:-ksuinit-aarch64}"
KSU_LKM_NAME="${KSU_LKM_NAME:-lkm-aarch64-android12-5.10_kernelsu.ko}"

IMS_APK="${IMS_APK:-$ADAPT_DIR/$IMS_APK_NAME}"
DONOR_IMAGE="${DONOR_IMAGE:-$RECOVERY_RES_DIR/$DONOR_NAME}"
FONT_PATH="${FONT_PATH:-$RESOURCES_DIR/font-patch/$FONT_NAME}"
UDFPS_DIR="${UDFPS_DIR:-$RESOURCES_DIR/udfps-fix}"
FPUI_DEX="${FPUI_DEX:-$UDFPS_DIR/$FPUI_NAME}"
KSUINIT="${KSUINIT:-$BOOT_PATCH_DIR/$KSUINIT_NAME}"
KSU_LKM="${KSU_LKM:-$BOOT_PATCH_DIR/$KSU_LKM_NAME}"

# sha256 of the release archive, pinned so a corrupted or swapped download
# fails loudly before any member is extracted.
ARCHIVE_SHA256="${ARCHIVE_SHA256:-274fc6dd8ea02b8c5ad48d194f907874dc0be62031fd154d37d39142e6a818d3}"

# sha256 of the release assets, checked again on each extracted member so a
# tampered archive cannot smuggle in a different payload.
IMS_APK_SHA256="${IMS_APK_SHA256:-09a72f205255a5d86b596373a4c85797decad9067beaaf7cee8df1a03d952fe8}"
DONOR_SHA256="${DONOR_SHA256:-86b2db6bca32607505a0c60fdb24d00c9ff66fc1337954e4937ade8fc0e24c23}"
FONT_SHA256="${FONT_SHA256:-e2a3c093b8de331b4a6dd362a129553ab0843413451198f8c97b93d80dc73749}"
FPUI_SHA256="${FPUI_SHA256:-80e961cf62ee59ef76c9511db1079d3747bbd5f22302e529c0a678f6d229437a}"
KSUINIT_SHA256="${KSUINIT_SHA256:-365c66e5435a9ecdb3dbb23ceda2d9253568defeee3682af95220087094eff5d}"
KSU_LKM_SHA256="${KSU_LKM_SHA256:-11373ebe84e2ff1848b0e075f6ad325b96f298f19c45db5c180a48119e476256}"

# Snapshots: one for gsi-adapt (device + GSI facts), one for recovery-patch
# (device facts only).
DEVICE_PROPS="${DEVICE_PROPS:-$ADAPT_DIR/props-pd2172f-a17.txt}"
RECOVERY_PROPS="${RECOVERY_PROPS:-$RECOVERY_RES_DIR/props-pd2172-a15.txt}"

FORCE=0
CHECK_ONLY=0
FROM_DEVICE=0
for arg in "$@"; do
  case "$arg" in
  -f | --force) FORCE=1 ;;
  -n | --check) CHECK_ONLY=1 ;;
  -d | --from-device) FROM_DEVICE=1 ;;
  -h | --help)
    sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  *)
    printf 'prepare-inputs: unknown argument %s\n' "$arg" >&2
    exit 2
    ;;
  esac
done

say() { printf '%s\n' "$*"; }
die() {
  printf 'prepare-inputs: %s\n' "$*" >&2
  exit 1
}

need() {
  command -v "$1" >/dev/null 2>&1 || die "$1 not found in PATH"
}

sha256_of() { sha256sum "$1" | cut -d' ' -f1; }

# Number of `[key]: [value]` lines in a snapshot.
prop_count() { grep -cE '^\[[^]]+\]:' "$1" || true; }

# True when the file is present, non-empty and (unless --force) reusable.
ready() {
  [[ -s "$1" ]] && ((!FORCE))
}

prepare_dirs() {
  mkdir -p "$ADAPT_DIR" "$RECOVERY_RES_DIR" "$BOOT_PATCH_DIR" "$UDFPS_DIR"
}

# --- scratch files -----------------------------------------------------------

# A unique directory under build/tmp/prepare-inputs holds the intermediate
# vendor image, the extracted build.prop files and the downloaded release
# archive. It is created once, before any scratch file is needed, and removed
# on exit, including on error. The name is randomised so cleanup can never
# touch a directory this script did not create.
WORK_DIR=""

make_work_dir() {
  [[ -n "$WORK_DIR" ]] && return 0
  mkdir -p "$PREPARE_TMP_DIR"
  WORK_DIR="$(mktemp -d "$PREPARE_TMP_DIR/fetch-XXXXXX")"
}

# Print a path inside the scratch directory. The caller must run
# make_work_dir first, so WORK_DIR is set in the main shell rather than in the
# subshell that `$(scratch ...)` creates.
scratch() {
  printf '%s\n' "$WORK_DIR/$1"
}

cleanup() {
  if [[ -n "$WORK_DIR" && -d "$WORK_DIR" ]]; then
    rm -rf -- "$WORK_DIR"
  fi
  # Leave no empty scratch directories behind; rmdir keeps concurrent runs safe.
  rmdir -- "$PREPARE_TMP_DIR" 2>/dev/null || true
  rmdir -- "$TMP_ROOT" 2>/dev/null || true
}
trap cleanup EXIT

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
    dump.erofs --cat --path="$inner" "$image" >"$out" 2>/dev/null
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
  local source="$OTA_PATH/firmware-update/recovery.img"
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

# --- vendor partition --------------------------------------------------------

VENDOR_IMAGE=""

# Assemble vendor.img from the OTA stream once, then reuse it. It is 1.6 GiB and
# only two small files are taken out of it, so it is deleted again on exit.
ensure_vendor_image() {
  [[ -n "$VENDOR_IMAGE" ]] && return 0
  [[ -f "$OTA_PATH/vendor.transfer.list" ]] ||
    die "vendor transfer list not found: $OTA_PATH/vendor.transfer.list"
  ((CHECK_ONLY)) && die "vendor partition is needed but --check cannot write"
  make_work_dir
  say "vendor: assembling from the OTA (1.6 GiB, once)"
  VENDOR_IMAGE="$(scratch vendor.img)"
  PYTHONPATH="$ROOT_DIR" python3 - "$OTA_PATH" "$VENDOR_IMAGE" <<'PY'
import sys
from pathlib import Path

from ota2fastboot.log import Log
from ota2fastboot.stream import extract_partition

ota = Path(sys.argv[1])
out = Path(sys.argv[2])
extract_partition(
    "vendor",
    ota / "vendor.transfer.list",
    out,
    0,
    Log(out.with_suffix(".log")),
)
PY
}

fetch_haptic() {
  local out="$RECOVERY_RES_DIR/aw8697_haptic.bin"
  if ready "$out"; then
    say "haptic firmware: present"
    return
  fi
  ((CHECK_ONLY)) && die "haptic firmware missing: $out"
  ensure_vendor_image
  say "haptic firmware: extracting from the vendor partition"
  extract_from_image "$VENDOR_IMAGE" /firmware/aw8697_haptic.bin "$out"
  say "  sha256 $(sha256_of "$out")"
}

# --- device properties -------------------------------------------------------

# `androidboot.hardware` is in the vendor_boot bootconfig, not in build.prop.
extract_boot_hardware() {
  local out="$1"
  local vendor_boot="$OTA_PATH/firmware-update/vendor_boot.img"
  : >"$out"
  [[ -f "$vendor_boot" ]] || return 0
  command -v unpack_bootimg >/dev/null 2>&1 || return 0
  local dir
  dir="$(scratch vendor_boot)"
  rm -rf -- "$dir"
  mkdir -p "$dir"
  unpack_bootimg --boot_img "$vendor_boot" --out "$dir" >/dev/null 2>&1 || return 0
  [[ -f "$dir/bootconfig" ]] || return 0
  grep -aoE 'androidboot\.hardware=[^[:space:]]+' "$dir/bootconfig" |
    head -1 | cut -d= -f2- >"$out" || true
}

# Build a props snapshot from the OTA vendor partition and, when requested, the
# GSI. Only the keys the profiles match on are emitted; the full runtime
# snapshot needs a device, hence --from-device.
synth_props() {
  local output="$1" with_gsi="$2"
  local vendor_prop gsi_prop hardware
  make_work_dir
  vendor_prop="$(scratch vendor-build.prop)"
  gsi_prop="$(scratch gsi-product-build.prop)"
  hardware="$(scratch boot-hardware.txt)"

  ensure_vendor_image
  extract_from_image "$VENDOR_IMAGE" /build.prop "$vendor_prop"
  if [[ "$with_gsi" == yes ]]; then
    [[ -f "$GSI_IMAGE" ]] || die "GSI image not found: $GSI_IMAGE"
    extract_from_image "$GSI_IMAGE" /system/product/etc/build.prop "$gsi_prop"
  else
    : >"$gsi_prop"
  fi
  extract_boot_hardware "$hardware"

  python3 - "$vendor_prop" "$gsi_prop" "$hardware" "$output" <<'PY'
import sys

vendor_path, gsi_path, hardware_path, out_path = sys.argv[1:5]


def parse(path):
    values = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


vendor = parse(vendor_path)
gsi = parse(gsi_path)

values = {}
for key in (
    "ro.board.platform",
    "ro.vndk.version",
    "ro.vendor.build.fingerprint",
    "ro.product.vendor.device",
    "ro.product.vendor.model",
    "ro.product.vendor.name",
):
    if key in vendor:
        values[key] = vendor[key]

# On a Treble device the system properties mirror the vendor ones.
for source, target in (
    ("ro.product.vendor.device", "ro.product.device"),
    ("ro.product.vendor.model", "ro.product.model"),
    ("ro.product.vendor.name", "ro.product.name"),
):
    if source in values:
        values[target] = values[source]

try:
    with open(hardware_path, encoding="utf-8", errors="replace") as handle:
        hardware = handle.read().strip()
except OSError:
    hardware = ""
if hardware:
    values["ro.boot.hardware"] = hardware

for key in (
    "ro.build.version.release",
    "ro.build.version.sdk",
    "ro.crdroid.version",
    "ro.crdroid.build.version",
):
    if key in gsi:
        values[key] = gsi[key]

with open(out_path, "w", encoding="utf-8") as dst:
    for key in sorted(values):
        dst.write(f"[{key}]: [{values[key]}]\n")
PY
}

# Replace values that identify one physical device, so a snapshot captured from
# a phone can be shared. Everything the profiles match on is kept.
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
  if ((FROM_DEVICE)); then
    need adb
    say "device props: reading from adb"
    sanitize_props adb "$DEVICE_PROPS"
    say "  wrote $DEVICE_PROPS (serial number and SIM identity removed)"
    return
  fi
  say "device props: deriving from the OTA vendor partition and the GSI"
  synth_props "$DEVICE_PROPS" yes
  say "  wrote $DEVICE_PROPS ($(prop_count "$DEVICE_PROPS") keys)"
}

fetch_recovery_props() {
  if ready "$RECOVERY_PROPS"; then
    say "recovery props: present"
    return
  fi
  ((CHECK_ONLY)) && die "recovery props missing: $RECOVERY_PROPS"
  if ((FROM_DEVICE)); then
    need adb
    say "recovery props: reading from adb (boot recovery first)"
    sanitize_props adb "$RECOVERY_PROPS"
    say "  wrote $RECOVERY_PROPS (serial number and SIM identity removed)"
    return
  fi
  say "recovery props: deriving from the OTA vendor partition"
  synth_props "$RECOVERY_PROPS" no
  say "  wrote $RECOVERY_PROPS ($(prop_count "$RECOVERY_PROPS") keys)"
}

# --- release archive ---------------------------------------------------------

verify_sha256() {
  local path="$1" expected="$2" label="$3"
  [[ -n "$expected" ]] || return 0
  local actual
  actual="$(sha256_of "$path")"
  [[ "$actual" == "$expected" ]] ||
    die "$label sha256 mismatch: $actual != $expected"
}

# Release members: "<archive member> <destination> <sha256> <label>".
# The archive member is rooted at the project directory (build/input/...).
RELEASE_MEMBERS=(
  "build/input/gsi-adapt/$IMS_APK_NAME|$IMS_APK|$IMS_APK_SHA256|IMS APK"
  "build/input/recovery-patch/$DONOR_NAME|$DONOR_IMAGE|$DONOR_SHA256|donor TWRP"
  "build/input/font-patch/$FONT_NAME|$FONT_PATH|$FONT_SHA256|font"
  "build/input/udfps-fix/$FPUI_NAME|$FPUI_DEX|$FPUI_SHA256|FingerprintUI dex"
  "build/input/boot-patch/$KSUINIT_NAME|$KSUINIT|$KSUINIT_SHA256|KernelSU init stub"
  "build/input/boot-patch/$KSU_LKM_NAME|$KSU_LKM|$KSU_LKM_SHA256|KernelSU LKM"
)
RELEASE_ARCHIVE_TOOL="$ROOT_DIR/dev/release-archive.py"

# Download the single archive into the scratch directory, verify its digest,
# then verify and extract only the pinned members into a scratch tree. Nothing
# is copied to the input directories until a member is actually requested.
RELEASE_EXTRACT=""
archive_ready() {
  [[ -n "$RELEASE_EXTRACT" ]] && return 0
  need gh
  need python3
  make_work_dir
  local archive="$WORK_DIR/$RELEASE_ARCHIVE_NAME"
  say "$RELEASE_TAG: downloading $RELEASE_ARCHIVE_NAME"
  gh release download "$RELEASE_TAG" --pattern "$RELEASE_ARCHIVE_NAME" --dir "$WORK_DIR" --clobber
  [[ -s "$archive" ]] || die "download failed: $archive"
  verify_sha256 "$archive" "$ARCHIVE_SHA256" "$RELEASE_ARCHIVE_NAME"

  # Verify every pinned member before extraction; the tool also rejects any
  # unexpected member, so the archive cannot smuggle in extra files.
  local member_pairs=() entry member dest sha label
  for entry in "${RELEASE_MEMBERS[@]}"; do
    IFS='|' read -r member dest sha label <<< "$entry"
    member_pairs+=("$sha  $member")
  done
  python3 "$RELEASE_ARCHIVE_TOOL" verify "$archive" "$ARCHIVE_SHA256" "${member_pairs[@]}" ||
    die "$RELEASE_ARCHIVE_NAME verification failed"

  RELEASE_EXTRACT="$WORK_DIR/extract"
  mkdir -p "$RELEASE_EXTRACT"
  # GNU tar auto-detects compression from the archive content, not the name.
  tar -xf "$archive" -C "$RELEASE_EXTRACT"
  say "  verified and extracted ${#RELEASE_MEMBERS[@]} members"
}

# Stage one archive member into its input directory, unless already present.
# Uses --force to re-derive even when a good copy exists.
stage_asset() {
  local member="$1" dest="$2" sha="$3" label="$4"
  if ready "$dest" && ((!FORCE)); then
    say "$label: present"
    verify_sha256 "$dest" "$sha" "$label"
    return
  fi
  ((CHECK_ONLY)) && die "$label missing: $dest"
  archive_ready
  local source="$RELEASE_EXTRACT/$member"
  [[ -f "$source" ]] || die "member not in archive: $member"
  verify_sha256 "$source" "$sha" "$label"
  mkdir -p "$(dirname "$dest")"
  cp -f "$source" "$dest"
  say "$label: staged to $dest"
  say "  sha256 $(sha256_of "$dest")"
}

fetch_ims_apk() {
  stage_asset \
    "build/input/gsi-adapt/$IMS_APK_NAME" "$IMS_APK" "$IMS_APK_SHA256" "IMS APK"
}

fetch_donor() {
  stage_asset \
    "build/input/recovery-patch/$DONOR_NAME" "$DONOR_IMAGE" "$DONOR_SHA256" "donor TWRP"
}

fetch_font() {
  stage_asset \
    "build/input/font-patch/$FONT_NAME" "$FONT_PATH" "$FONT_SHA256" "font"
}

# Stock FingerprintUI dex for the UDFPS fix module. Firmware-derived and tied
# to FPUI_BASE; published in the release archive so the module builds offline.
fetch_fpui_dex() {
  stage_asset \
    "build/input/udfps-fix/$FPUI_NAME" "$FPUI_DEX" "$FPUI_SHA256" "FingerprintUI dex ($FPUI_BASE)"
}

fetch_ksuinit() {
  stage_asset \
    "build/input/boot-patch/$KSUINIT_NAME" "$KSUINIT" "$KSUINIT_SHA256" "KernelSU init stub"
}

fetch_ksu_lkm() {
  stage_asset \
    "build/input/boot-patch/$KSU_LKM_NAME" "$KSU_LKM" "$KSU_LKM_SHA256" "KernelSU LKM ($KSU_LKM_NAME)"
}

# --- reporting ---------------------------------------------------------------

summary() {
  say ""
  say "inputs under $RESOURCES_DIR:"
  local path
  for path in \
    "$FONT_PATH" \
    "$ADAPT_DIR/framework-res.apk" \
    "$ADAPT_DIR/$IMS_APK_NAME" \
    "$DEVICE_PROPS" \
    "$RECOVERY_RES_DIR/recovery-stock.img" \
    "$DONOR_IMAGE" \
    "$RECOVERY_PROPS" \
    "$RECOVERY_RES_DIR/aw8697_haptic.bin" \
    "$FPUI_DEX" \
    "$KSUINIT" \
    "$KSU_LKM"; do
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
fetch_font
fetch_framework_res
link_stock_recovery
fetch_donor
fetch_haptic
fetch_device_props
fetch_recovery_props
fetch_ims_apk
fetch_fpui_dex
fetch_ksuinit
fetch_ksu_lkm
summary

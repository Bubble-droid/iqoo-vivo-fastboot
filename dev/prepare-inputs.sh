#!/usr/bin/env bash

# Prepare the build-time inputs of tools/gsi-adapt, tools/recovery-patch,
# tools/font-patch, tools/boot-patch and the modules.
#
# Everything that can be derived from the two baselines is derived or
# synthesised here; only the assets that cannot be derived are downloaded from
# the `build-inputs` release. Inputs are written to build/input/, which is
# git-ignored, and verified against pinned sha256 values.
#
# The OTA and GSI baselines can also be fetched as optional steps:
#   --fetch-firmware       download the split stock OTA release if missing
#   --fetch-gsi VARIANT    download the crDroid GSI (GAPPS or VANILLA)
#   --gsi-variant VARIANT  select the GSI baseline (default GAPPS)
#
# The device property snapshots are synthesised from the OTA vendor partition
# and the GSI, so a build works without a connected phone. Pass --from-device
# to read the full `getprop` of the attached device instead.
#
# Override any path from the environment. Scratch files live under
# build/tmp/prepare-inputs/ and are removed on exit. Release assets are
# downloaded with `gh` when available; without `gh` the script falls back to
# direct HTTPS downloads through Python 3 (set RELEASE_REPO=owner/repo when the
# repository cannot be derived from origin).
#
#   ./dev/prepare-inputs.sh                # derive what is missing
#   ./dev/prepare-inputs.sh --from-device  # capture props from adb
#   ./dev/prepare-inputs.sh --force        # re-derive everything
#   ./dev/prepare-inputs.sh --check        # verify only, never write
#   ./dev/prepare-inputs.sh --fetch-firmware --fetch-gsi GAPPS
#   ./dev/prepare-inputs.sh --gsi-variant VANILLA

set -euo pipefail

ROOT_DIR="$(git rev-parse --show-toplevel)"
cd "$ROOT_DIR"

say() { printf '%s\n' "$*"; }
die() {
  printf 'prepare-inputs: %s\n' "$*" >&2
  exit 1
}

# Legacy `.android` is still accepted when the new location is not present.
ANDROID_INPUT_DIR="build/input/android"
if [[ ! -e "$ANDROID_INPUT_DIR" && -e .android ]]; then
  ANDROID_INPUT_DIR=".android"
fi
OTA_DIR="${OTA_DIR:-$ANDROID_INPUT_DIR/firmwares/update-full}"
OTA_PACKAGE="${OTA_PACKAGE:-PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full}"
OTA_PATH="$OTA_DIR/$OTA_PACKAGE"
OTA_ARCHIVE_NAME="${OTA_ARCHIVE_NAME:-$OTA_PACKAGE.zip}"
GSI_DIR="${GSI_DIR:-$ANDROID_INPUT_DIR/gsi/cr-droid}"
GSI_BASENAME="${GSI_BASENAME:-crDroid-13.1-GSI_treble_arm64-ab}"
GSI_RELEASE_REPO="${GSI_RELEASE_REPO:-Doze-off/crdroid_gsi_treble}"
GSI_RELEASE_TAG="${GSI_RELEASE_TAG:-2026-12-02}"
GSI_RELEASE_DATE="${GSI_RELEASE_DATE:-20261202}"
FIRMWARE_RELEASE_TAG="${FIRMWARE_RELEASE_TAG:-firmware-pd2172f-a15}"
FIRMWARE_PART_PREFIX="${FIRMWARE_PART_PREFIX:-pd2172f-a15.part-}"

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

# Pinned baseline sources. The stock OTA archive is split across the
# firmware-pd2172f-a15 release; the GSI assets come from the crDroid upstream
# release. Both are checked again after downloading and after extraction.
OTA_ARCHIVE_SHA256="${OTA_ARCHIVE_SHA256:-9a6ed360aa11fc7df1aed5903178f2b2b738e3755f06959717c79466ce5dadb6}"

FORCE=0
CHECK_ONLY=0
FROM_DEVICE=0
FETCH_FIRMWARE=0
FETCH_GSI=""
GSI_VARIANT_ARG=""

normalize_gsi_variant() {
  local value
  value="$(printf '%s' "$1" | tr '[:lower:]' '[:upper:]')"
  case "$value" in
  GAPPS | VANILLA)
    printf '%s\n' "$value"
    return 0
    ;;
  *)
    return 1
    ;;
  esac
}

while (($#)); do
  case "$1" in
  -f | --force)
    FORCE=1
    shift
    ;;
  -n | --check)
    CHECK_ONLY=1
    shift
    ;;
  -d | --from-device)
    FROM_DEVICE=1
    shift
    ;;
  --fetch-firmware)
    FETCH_FIRMWARE=1
    shift
    ;;
  --fetch-gsi)
    (($# >= 2)) || die "--fetch-gsi needs GAPPS or VANILLA"
    FETCH_GSI="$(normalize_gsi_variant "$2")" ||
      die "invalid --fetch-gsi '$2' (expected GAPPS or VANILLA)"
    shift 2
    ;;
  --fetch-gsi=*)
    FETCH_GSI="$(normalize_gsi_variant "${1#*=}")" ||
      die "invalid --fetch-gsi '${1#*=}' (expected GAPPS or VANILLA)"
    shift
    ;;
  --gsi-variant)
    (($# >= 2)) || die "--gsi-variant needs GAPPS or VANILLA"
    GSI_VARIANT_ARG="$(normalize_gsi_variant "$2")" ||
      die "invalid --gsi-variant '$2' (expected GAPPS or VANILLA)"
    shift 2
    ;;
  --gsi-variant=*)
    GSI_VARIANT_ARG="$(normalize_gsi_variant "${1#*=}")" ||
      die "invalid --gsi-variant '${1#*=}' (expected GAPPS or VANILLA)"
    shift
    ;;
  -h | --help)
    sed -n '2,/^$/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  *)
    printf 'prepare-inputs: unknown argument %s\n' "$1" >&2
    exit 2
    ;;
  esac
done

if [[ -n "$GSI_VARIANT_ARG" && -n "$FETCH_GSI" && "$GSI_VARIANT_ARG" != "$FETCH_GSI" ]]; then
  die "--gsi-variant $GSI_VARIANT_ARG conflicts with --fetch-gsi $FETCH_GSI"
fi
if [[ -n "$GSI_VARIANT_ARG" ]]; then
  GSI_VARIANT="$GSI_VARIANT_ARG"
elif [[ -n "$FETCH_GSI" ]]; then
  GSI_VARIANT="$FETCH_GSI"
else
  GSI_VARIANT="$(normalize_gsi_variant "${GSI_VARIANT:-GAPPS}")" ||
    die "invalid GSI_VARIANT '${GSI_VARIANT}' (expected GAPPS or VANILLA)"
fi
GSI_IMAGE="${GSI_IMAGE:-$GSI_DIR/$GSI_BASENAME-$GSI_VARIANT-$GSI_RELEASE_DATE.img}"
GSI_ARCHIVE_NAME="${GSI_ARCHIVE_NAME:-$GSI_BASENAME-$GSI_VARIANT-$GSI_RELEASE_DATE.img.xz}"
case "$GSI_VARIANT" in
GAPPS)
  default_gsi_archive_sha256="308ca0628e80a731bda1f1528efe773c615f5b0ade14e3938a958f5262be9813"
  default_gsi_image_sha256="d0f549633511134dea04ac02524c751739d75fdf4003100c85a8c6aed3c1e7af"
  ;;
VANILLA)
  default_gsi_archive_sha256="3802ef2a6a56170e07afc0cd092d1492f81e5aa5e99c63c242ccfcae32267b7c"
  default_gsi_image_sha256="23be13344446f854e20acd47e1bbae61f0043c4e01eff0d3519e6b2326f5bf6f"
  ;;
esac
GSI_ARCHIVE_SHA256="${GSI_ARCHIVE_SHA256:-$default_gsi_archive_sha256}"
GSI_IMAGE_SHA256="${GSI_IMAGE_SHA256:-$default_gsi_image_sha256}"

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
OTA_STAGE=""
GSI_TMP=""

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
  if [[ -n "$OTA_STAGE" && -d "$OTA_STAGE" ]]; then
    rm -rf -- "$OTA_STAGE"
  fi
  if [[ -n "$GSI_TMP" && -f "$GSI_TMP" ]]; then
    rm -f -- "$GSI_TMP"
  fi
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

# Print owner/repo for releases hosted in this repository. RELEASE_REPO (or
# GITHUB_REPOSITORY) wins; otherwise derive it from origin so the gh-less
# download path knows which repository to query.
project_release_repo() {
  if [[ -n "${RELEASE_REPO:-}" ]]; then
    printf '%s\n' "$RELEASE_REPO"
    return 0
  fi
  if [[ -n "${GITHUB_REPOSITORY:-}" ]]; then
    printf '%s\n' "$GITHUB_REPOSITORY"
    return 0
  fi
  local url
  url="$(git config --get remote.origin.url 2>/dev/null || true)"
  url="${url%/}"
  url="${url%.git}"
  case "$url" in
  git@*:*)
    url="${url#*:}"
    ;;
  ssh://*/*/* | https://*/*/* | http://*/*/* | git://*/*/*)
    url="${url#*://}"
    url="${url#*/}"
    ;;
  esac
  url="${url#/}"
  [[ "$url" =~ ^[^/]+/[^/]+$ ]] || return 1
  printf '%s\n' "$url"
}

# Download release assets matching <pattern> into <dir>. With gh installed this
# keeps using `gh release download` (passing --repo only when <gh_repo> is set,
# matching the previous per-release behavior); without gh it falls back to
# direct HTTPS through Python 3 so a host without the GitHub CLI can still
# fetch releases.
release_download() {
  local repo="$1" tag="$2" pattern="$3" dir="$4" gh_repo="${5:-}"
  mkdir -p "$dir"
  if command -v gh >/dev/null 2>&1; then
    if [[ -n "$gh_repo" ]]; then
      gh release download "$tag" --repo "$gh_repo" --pattern "$pattern" --dir "$dir" --clobber
    else
      gh release download "$tag" --pattern "$pattern" --dir "$dir" --clobber
    fi
    return 0
  fi
  need python3
  [[ -n "$repo" ]] ||
    die "gh not found and no GitHub repository configured (set RELEASE_REPO=owner/repo)"
  python3 - "$repo" "$tag" "$pattern" "$dir" <<'PY'
import fnmatch
import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

repo, tag, pattern, dest_dir = sys.argv[1:5]
server_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
headers = {"User-Agent": "prepare-inputs"}
token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
if token:
    headers["Authorization"] = f"Bearer {token}"
NET_ERRORS = (
    urllib.error.HTTPError,
    urllib.error.URLError,
    OSError,
    http.client.HTTPException,
)
LOOKUP_ERRORS = NET_ERRORS + (ValueError,)


def open_url(url, extra_headers=None):
    request_headers = dict(headers)
    if extra_headers:
        request_headers.update(extra_headers)
    request = urllib.request.Request(url, headers=request_headers)
    return urllib.request.urlopen(request, timeout=60)


def download(url, name):
    if name in ("", ".", "..") or "/" in name or "\\" in name:
        raise SystemExit(f"unsafe release asset name: {name!r}")
    target = os.path.join(dest_dir, name)
    print(f"  downloading {name}", flush=True)
    with open_url(url) as response, open(target, "wb") as out:
        expected = response.headers.get("Content-Length")
        total = 0
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            total += len(chunk)
    if expected is not None and int(expected) != total:
        raise SystemExit(
            f"short download for {name}: got {total} bytes, expected {expected}"
        )


def asset_url(name):
    quoted_tag = urllib.parse.quote(tag, safe="")
    quoted_name = urllib.parse.quote(name, safe="")
    return f"{server_url}/{repo}/releases/download/{quoted_tag}/{quoted_name}"


if any(char in pattern for char in "*?["):
    api = f"{api_url}/repos/{repo}/releases/tags/{urllib.parse.quote(tag, safe='')}"
    try:
        with open_url(api, {"Accept": "application/vnd.github+json"}) as response:
            release = json.load(response)
    except LOOKUP_ERRORS as exc:
        raise SystemExit(f"release lookup failed: {api}: {exc}")
    assets = [
        asset
        for asset in release.get("assets", [])
        if fnmatch.fnmatchcase(asset.get("name", ""), pattern)
    ]
    if not assets:
        raise SystemExit(f"no assets matched {pattern} in release {tag} ({repo})")
    try:
        for asset in assets:
            name = asset["name"]
            download(asset.get("browser_download_url") or asset_url(name), name)
    except NET_ERRORS as exc:
        raise SystemExit(f"download failed: {exc}")
else:
    url = asset_url(pattern)
    try:
        download(url, pattern)
    except NET_ERRORS as exc:
        raise SystemExit(f"download failed: {url}: {exc}")
PY
}

# Download the single archive into the scratch directory, verify its digest,
# then verify and extract only the pinned members into a scratch tree. Nothing
# is copied to the input directories until a member is actually requested.
RELEASE_EXTRACT=""
archive_ready() {
  [[ -n "$RELEASE_EXTRACT" ]] && return 0
  need python3
  make_work_dir
  local archive="$WORK_DIR/$RELEASE_ARCHIVE_NAME" repo
  repo="$(project_release_repo || true)"
  say "$RELEASE_TAG: downloading $RELEASE_ARCHIVE_NAME"
  release_download "$repo" "$RELEASE_TAG" "$RELEASE_ARCHIVE_NAME" "$WORK_DIR"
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

# --- optional OTA / GSI baselines -------------------------------------------

ota_ready() {
  [[ -d "$OTA_PATH" &&
    -f "$OTA_PATH/META-INF/com/android/metadata" &&
    -f "$OTA_PATH/vendor.transfer.list" &&
    -f "$OTA_PATH/firmware-update/recovery.img" ]]
}

extract_ota_zip() {
  local archive="$1" dest="$2"
  python3 - "$archive" "$dest" <<'PY'
import os
import shutil
import stat
import sys
import zipfile

archive, dest = sys.argv[1], sys.argv[2]
root = os.path.realpath(dest)
os.makedirs(root, exist_ok=True)
extracted = 0
with zipfile.ZipFile(archive) as bundle:
    for info in bundle.infolist():
        name = info.filename
        parts = [part for part in name.split("/") if part]
        if not parts or name.startswith("/") or any(part in (".", "..") for part in parts):
            raise SystemExit(f"unsafe member in {archive}: {name!r}")
        target = os.path.realpath(os.path.join(root, *parts))
        if os.path.commonpath([root, target]) != root:
            raise SystemExit(f"member escapes extraction root: {name!r}")
        mode = (info.external_attr >> 16) & 0xFFFF
        if name.endswith("/") or stat.S_ISDIR(mode):
            os.makedirs(target, exist_ok=True)
            continue
        if stat.S_ISLNK(mode):
            raise SystemExit(f"symlink not supported in OTA archive: {name!r}")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with bundle.open(info) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        if mode:
            os.chmod(target, stat.S_IMODE(mode))
        extracted += 1
if not extracted:
    raise SystemExit(f"empty archive: {archive}")
PY
}

fetch_firmware() {
  ((FETCH_FIRMWARE)) || return 0
  if ota_ready; then
    say "firmware: present ($OTA_PATH)"
    return
  fi
  ((CHECK_ONLY)) &&
    die "firmware missing: $OTA_PATH (run without --check and with --fetch-firmware)"
  [[ ! -e "$OTA_PATH" ]] ||
    die "OTA directory exists but is incomplete: $OTA_PATH (remove it or point OTA_DIR elsewhere)"
  need python3
  make_work_dir

  local archive="" local_archive="$OTA_DIR/$OTA_ARCHIVE_NAME"
  if [[ -f "$local_archive" ]]; then
    say "firmware: verifying $local_archive"
    verify_sha256 "$local_archive" "$OTA_ARCHIVE_SHA256" "$OTA_ARCHIVE_NAME"
    archive="$local_archive"
  else
    local parts_dir repo
    parts_dir="$(scratch firmware-parts)"
    mkdir -p "$parts_dir"
    repo="$(project_release_repo || true)"
    say "$FIRMWARE_RELEASE_TAG: downloading ${FIRMWARE_PART_PREFIX}*"
    release_download "$repo" "$FIRMWARE_RELEASE_TAG" "${FIRMWARE_PART_PREFIX}*" "$parts_dir"
    local -a parts=() part
    while IFS= read -r part; do
      parts+=("$part")
    done < <(find "$parts_dir" -maxdepth 1 -type f -name "${FIRMWARE_PART_PREFIX}*" | LC_ALL=C sort)
    ((${#parts[@]})) ||
      die "no assets matched ${FIRMWARE_PART_PREFIX}* in release $FIRMWARE_RELEASE_TAG"
    archive="$(scratch "$OTA_ARCHIVE_NAME")"
    say "  assembling ${#parts[@]} parts"
    cat -- "${parts[@]}" >"$archive"
    verify_sha256 "$archive" "$OTA_ARCHIVE_SHA256" "$OTA_ARCHIVE_NAME"
    rm -rf -- "$parts_dir"
  fi

  say "firmware: extracting $OTA_ARCHIVE_NAME"
  mkdir -p "$OTA_DIR"
  OTA_STAGE="$(mktemp -d "$OTA_DIR/.${OTA_PACKAGE}.fetch-XXXXXX")"
  extract_ota_zip "$archive" "$OTA_STAGE"
  [[ -f "$OTA_STAGE/META-INF/com/android/metadata" ]] ||
    die "extracted OTA is missing META-INF/com/android/metadata"
  mv -- "$OTA_STAGE" "$OTA_PATH"
  OTA_STAGE=""
  say "  wrote $OTA_PATH"
}

fetch_gsi() {
  [[ -n "$FETCH_GSI" ]] || return 0
  if [[ -s "$GSI_IMAGE" ]] && ((!FORCE)); then
    say "GSI ($GSI_VARIANT): present ($GSI_IMAGE)"
    return
  fi
  ((CHECK_ONLY)) &&
    die "GSI image missing: $GSI_IMAGE (run without --check and with --fetch-gsi $GSI_VARIANT)"
  need xz
  make_work_dir

  local download_dir archive
  download_dir="$(scratch gsi-download)"
  mkdir -p "$download_dir"
  archive="$download_dir/$GSI_ARCHIVE_NAME"
  say "$GSI_RELEASE_REPO@$GSI_RELEASE_TAG: downloading $GSI_ARCHIVE_NAME"
  release_download "$GSI_RELEASE_REPO" "$GSI_RELEASE_TAG" "$GSI_ARCHIVE_NAME" "$download_dir" "$GSI_RELEASE_REPO"
  verify_sha256 "$archive" "$GSI_ARCHIVE_SHA256" "$GSI_ARCHIVE_NAME"

  say "GSI ($GSI_VARIANT): decompressing to $GSI_IMAGE"
  mkdir -p "$(dirname "$GSI_IMAGE")"
  GSI_TMP="$(mktemp "$(dirname "$GSI_IMAGE")/.${GSI_IMAGE##*/}.fetch-XXXXXX")"
  xz -dc -- "$archive" >"$GSI_TMP"
  verify_sha256 "$GSI_TMP" "$GSI_IMAGE_SHA256" "${GSI_VARIANT} GSI image"
  chmod 0644 "$GSI_TMP"
  mv -f -- "$GSI_TMP" "$GSI_IMAGE"
  GSI_TMP=""
  say "  wrote $GSI_IMAGE"
  say "  sha256 $GSI_IMAGE_SHA256"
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
fetch_firmware
fetch_gsi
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

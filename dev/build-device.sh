#!/usr/bin/env bash

# Example local build wrapper for this device.
#
# dev/build-gsi.sh is generic and carries no defaults. This script fills them in for
# one device and firmware combination, prepares the tool inputs, and runs the
# full chain:
#
#   prepare-inputs -> gsi-adapt -> recovery-patch -> boot-patch
#   -> ota2fastboot
#
# KernelSU / Xposed modules are not built here; run `./dev/build-modules.sh`
# separately (they are installed after flashing, not baked into the OTA).
#
# Copy it, or keep your own variant outside the repository, when your device,
# OTA, GSI or font differ. Every value can be overridden from the environment;
# a matching ota2fastboot option on the command line still wins.
#
#   ./dev/build-device.sh                 # full build (GAPPS GSI)
#   ./dev/build-device.sh --dry-run       # preview, write nothing
#   ./dev/build-device.sh --help          # ota2fastboot help
#   ./dev/build-device.sh --skip gsi-adapt,recovery-patch
#   ./dev/build-device.sh --skip prepare-inputs --skip recovery-patch
#   ./dev/build-device.sh --gsi-variant VANILLA
#
# --gsi-variant accepts GAPPS or VANILLA (default GAPPS; also GSI_VARIANT).
# It selects the default GSI filename unless GSI_IMAGE is set explicitly, is
# passed to dev/prepare-inputs.sh, and is removed before forwarding args to
# ota2fastboot.
#
# --skip names a step to leave out this run. Repeat it or use a comma-separated
# list. Available steps: prepare-inputs, gsi-adapt, recovery-patch, boot-patch.
# When a tool is skipped, the artifact it would produce is not passed to
# ota2fastboot (e.g. skipping recovery-patch drops --recovery).
# SKIP_STEPS provides the same list from the environment.
#
# Requirements: the OTA and the GSI below must exist, and an AVB private key is
# needed for signing. `dev/prepare-inputs.sh` downloads the assets that cannot be
# derived from them.

set -euo pipefail

ROOT_DIR="$(git rev-parse --show-toplevel)"
cd "$ROOT_DIR"

# --- personal inputs ---------------------------------------------------------

# AVB signing key. Generate one with `avbtool make_key` if you do not have it;
# never commit it.
AVB_KEY="${AVB_KEY:-${XDG_CONFIG_HOME:-$HOME/.config}/iqoo-vivo-fastboot/avb.pem}"

PACKAGE_NAME="${PACKAGE_NAME:-PD2172F_EX_A_15.3.19.0.W30.V000L1}"
# Legacy `.android` and `resources/` are still accepted when the new locations
# are absent, so an existing workspace keeps working without a migration.
ANDROID_INPUT_DIR="build/input/android"
if [[ ! -e "$ANDROID_INPUT_DIR" && -e .android ]]; then
  ANDROID_INPUT_DIR=".android"
fi
OTA_DIR="${OTA_DIR:-$ANDROID_INPUT_DIR/firmwares/update-full}"
GSI_DIR="${GSI_DIR:-$ANDROID_INPUT_DIR/gsi}"
# GSI_IMAGE and the default OUTPUT_DIR depend on --gsi-variant; resolved after
# argument parsing below.

INPUT_DIR="${INPUT_DIR:-${RESOURCES_DIR:-build/input}}"
ADAPT_DIR="$INPUT_DIR/gsi-adapt"
RECOVERY_DIR="$INPUT_DIR/recovery-patch"
BOOT_DIR="$INPUT_DIR/boot-patch"
# gsi-adapt writes overrides here; ota2fastboot reads the tree via
# --overrides. Standalone font-patch can also target this directory. It is an
# input to the final build, not a user-facing deliverable.
OVERRIDES_DIR="${OVERRIDES_DIR:-$INPUT_DIR/overrides}"

OTA_PACKAGE="${OTA_PACKAGE:-$OTA_DIR/$PACKAGE_NAME-update-full}"

# Deliverables meant for manual installation or flashing live under build/out.
RECOVERY_OUTPUT_DIR="${RECOVERY_OUTPUT_DIR:-./build/out/patches/recovery-patch}"
BOOT_OUTPUT_DIR="${BOOT_OUTPUT_DIR:-./build/out/patches/boot-patch}"

# --- inputs written by dev/prepare-inputs.sh --------------------------------

RECOVERY_IMAGE="${RECOVERY_IMAGE:-$RECOVERY_OUTPUT_DIR/recovery-pd2172-twrp-3.7.1.img}"
RECOVERY_DONOR="${RECOVERY_DONOR:-$RECOVERY_DIR/recovery-taro-20260906.img}"
RECOVERY_STOCK="${RECOVERY_STOCK:-$RECOVERY_DIR/recovery-stock.img}"
RECOVERY_PROPS="${RECOVERY_PROPS:-$RECOVERY_DIR/props-pd2172-a15.txt}"
RECOVERY_HAPTIC="${RECOVERY_HAPTIC:-$RECOVERY_DIR/aw8697_haptic.bin}"

BOOT_IMAGE="${BOOT_IMAGE:-$BOOT_OUTPUT_DIR/boot-patched.img}"

GSI_ADAPT_PROFILE="${GSI_ADAPT_PROFILE:-pd2172f-a16-crdroid}"
GSI_ADAPT_PROPS="${GSI_ADAPT_PROPS:-$ADAPT_DIR/props-pd2172f-a17.txt}"
GSI_ADAPT_FRAMEWORK_RES="${GSI_ADAPT_FRAMEWORK_RES:-$ADAPT_DIR/framework-res.apk}"
GSI_ADAPT_IMS_APK="${GSI_ADAPT_IMS_APK:-$ADAPT_DIR/org.codeaurora.ims.apk}"
GSI_ADAPT_KEYSTORE="${GSI_ADAPT_KEYSTORE:-${XDG_CONFIG_HOME:-$HOME/.config}/iqoo-vivo-fastboot/gsi-adapt.p12}"

# --- helpers -----------------------------------------------------------------

say() { printf '%s\n' "$*" >&2; }
die() {
  printf 'build-device: %s\n' "$*" >&2
  exit 2
}

# Preview and help must not rebuild the recovery image or the overrides.
TOOL_EXTRA=()
SKIP_LIST=""
for arg in "$@"; do
  case "$arg" in
  -h | --help)
    exec ./dev/build-gsi.sh "$@"
    ;;
  --dry-run)
    TOOL_EXTRA+=(--dry-run)
    ;;
  --skip=*)
    SKIP_LIST="${SKIP_LIST:+${SKIP_LIST},}${arg#--skip=}"
    ;;
  --skip)
    # Value is consumed by the loop below via a positional marker.
    ;;
  *)
    ;;
  esac
done

# --skip and --gsi-variant take values; collect them separately so their values
# are not mistaken for the positional OTA directory. Both repeated flags and
# comma lists are accepted for --skip.
skip_values=()
gsi_variant_values=()
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  case "${args[i]}" in
  --skip)
    ((i + 1 < ${#args[@]})) || die "--skip needs a step name"
    skip_values+=("${args[i + 1]}")
    i=$((i + 1))
    ;;
  --gsi-variant)
    ((i + 1 < ${#args[@]})) || die "--gsi-variant needs GAPPS or VANILLA"
    gsi_variant_values+=("${args[i + 1]}")
    i=$((i + 1))
    ;;
  --gsi-variant=*) gsi_variant_values+=("${args[i]#*=}") ;;
  esac
done
for value in "${skip_values[@]}"; do
  SKIP_LIST="${SKIP_LIST:+${SKIP_LIST},}${value}"
done
SKIP_LIST="${SKIP_STEPS:-}${SKIP_LIST:+,${SKIP_LIST}}"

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

for value in "${gsi_variant_values[@]}"; do
  GSI_VARIANT="$(normalize_gsi_variant "$value")" ||
    die "invalid --gsi-variant '$value' (expected GAPPS or VANILLA)"
done
GSI_VARIANT="$(normalize_gsi_variant "${GSI_VARIANT:-GAPPS}")" ||
  die "invalid GSI_VARIANT '${GSI_VARIANT}' (expected GAPPS or VANILLA)"
GSI_VARIANT_LOWER="$(printf '%s' "$GSI_VARIANT" | tr '[:upper:]' '[:lower:]')"
GSI_IMAGE="${GSI_IMAGE:-$GSI_DIR/cr-droid/crDroid-13.1-GSI_treble_arm64-ab-$GSI_VARIANT-20261202.img}"
OUTPUT_DIR="${OUTPUT_DIR:-./build/out/fastboot/$PACKAGE_NAME-crdroid-13.1-gsi-$GSI_VARIANT_LOWER-fastboot}"

SKIPPABLE_STEPS=(
  prepare-inputs
  gsi-adapt
  recovery-patch
  boot-patch
)
# Removed steps remain accepted so existing --skip lists keep working.
LEGACY_SKIP_STEPS=(
  font-patch
  udfps-module
  display-color-module
  brightness-module
  battery-module
  doze-module
)
declare -A SKIP=()
if [[ -n "$SKIP_LIST" ]]; then
  IFS=',' read -r -a requested_skips <<< "$SKIP_LIST"
  for raw in "${requested_skips[@]}"; do
    name="$(printf '%s' "$raw" | tr -d '[:space:]')"
    [[ -n "$name" ]] || continue
    valid=0
    for step in "${SKIPPABLE_STEPS[@]}"; do
      [[ "$name" == "$step" ]] && { valid=1; break; }
    done
    if ((valid)); then
      SKIP["$name"]=1
      continue
    fi
    legacy=0
    for step in "${LEGACY_SKIP_STEPS[@]}"; do
      [[ "$name" == "$step" ]] && { legacy=1; break; }
    done
    if ((legacy)); then
      say "build-device: ignoring removed step '$name' (modules: ./dev/build-modules.sh; font-patch: tools/font-patch/font-patch)"
      continue
    fi
    die "unknown --skip step '$name' (available: ${SKIPPABLE_STEPS[*]})"
  done
fi
skipped() { [[ -n "${SKIP[$1]:-}" ]]; }

# dev/build-gsi.sh splits every --tool string with shlex; quote the tokens here so
# paths with spaces or shell metacharacters survive that round trip.
tool_string() {
  python3 -c 'import shlex, sys; print(shlex.join(sys.argv[1:]))' "$@"
}

# Print the caller's positional OTA directory, if any. --tool is a dev/build-gsi.sh
# option, so its value must not be mistaken for the OTA directory.
find_positional() {
  python3 - "$@" <<'PY'
import sys
from ota2fastboot.cli import make_parser

value_options = {
    option
    for action in make_parser()._actions
    if action.nargs != 0
    for option in action.option_strings
}
value_options.add("--tool")
value_options.add("--skip")
value_options.add("--gsi-variant")
args = sys.argv[1:]
expect_value = False
for arg in args:
    if expect_value:
        expect_value = False
    elif arg.startswith("--") and "=" in arg:
        continue
    elif arg.startswith("-"):
        if arg in value_options:
            expect_value = True
    else:
        print(arg)
        sys.exit(0)
sys.exit(1)
PY
}

# --- checks ------------------------------------------------------------------

[[ -d "$OTA_PACKAGE" ]] || die "OTA not found: $OTA_PACKAGE (set PACKAGE_NAME or pass the path)"
[[ -f "$GSI_IMAGE" ]] || die "GSI image not found: $GSI_IMAGE (set GSI_IMAGE)"

if [[ ! -f "$AVB_KEY" ]]; then
  cat >&2 <<EOF
build-device: AVB key not found: $AVB_KEY

ota2fastboot signs the images it rebuilds, so it needs a private key.
Create one and keep it outside the repository:

  ./dev/generate-keys.sh

Or point AVB_KEY at an existing key (the tools sign with SHA256_RSA2048, so
the key must be RSA 2048 bits).
EOF
  exit 2
fi

# --- inputs ------------------------------------------------------------------

# Prepare anything missing. --check keeps a preview from downloading, and a
# missing input then fails here with the exact path instead of mid-build.
if skipped prepare-inputs; then
  say "build-device: skipping prepare-inputs (--skip prepare-inputs)"
elif [[ ! " ${TOOL_EXTRA[*]:-} " =~ " --dry-run " ]]; then
  ./dev/prepare-inputs.sh --gsi-variant "$GSI_VARIANT"
else
  ./dev/prepare-inputs.sh --check --gsi-variant "$GSI_VARIANT" ||
    say "build-device: some inputs are missing; run ./dev/prepare-inputs.sh"
fi

# --- arguments ---------------------------------------------------------------

USER_PACKAGE="$(find_positional "$@" || true)"
ARGS=()
if [[ -n "$USER_PACKAGE" ]]; then
  ARGS+=("$USER_PACKAGE")
else
  ARGS+=("$OTA_PACKAGE")
fi

ARGS+=(
  --gsi "$GSI_IMAGE"
  --overrides "$OVERRIDES_DIR"
  --avb-key "$AVB_KEY"
  --output "$OUTPUT_DIR"
  --force
)

# recovery-patch writes RECOVERY_IMAGE during the build, so a preview runs
# before the file exists. Skip --recovery only for --dry-run; a real build
# passes it and ota2fastboot sees the image the tool just produced.
if skipped recovery-patch; then
  say "build-device: skipping --recovery (recovery-patch skipped)"
elif [[ ! " ${TOOL_EXTRA[*]:-} " =~ " --dry-run " ]] || [[ -f "$RECOVERY_IMAGE" ]]; then
  ARGS+=(--recovery "$RECOVERY_IMAGE")
else
  say "build-device: $RECOVERY_IMAGE not built yet; preview without --recovery"
fi

# boot-patch runs as the last tool step and writes BOOT_IMAGE. A preview does
# not write it, so pass --boot only when the image already exists.
if skipped boot-patch; then
  say "build-device: skipping --boot (boot-patch skipped)"
elif [[ ! " ${TOOL_EXTRA[*]:-} " =~ " --dry-run " ]] || [[ -f "$BOOT_IMAGE" ]]; then
  ARGS+=(--boot "$BOOT_IMAGE")
else
  say "build-device: $BOOT_IMAGE not built yet; preview without --boot"
fi

if ! skipped gsi-adapt; then
  ARGS+=(
    --tool "$(tool_string gsi-adapt build \
      --profile "$GSI_ADAPT_PROFILE" \
      --device-props "$GSI_ADAPT_PROPS" \
      --framework-res "$GSI_ADAPT_FRAMEWORK_RES" \
      --ims-apk "$GSI_ADAPT_IMS_APK" \
      --keystore "$GSI_ADAPT_KEYSTORE" \
      --output "$OVERRIDES_DIR" \
      --force \
      "${TOOL_EXTRA[@]}")"
  )
fi

if ! skipped recovery-patch; then
  ARGS+=(
    --tool "$(tool_string recovery-patch \
      --donor "$RECOVERY_DONOR" \
      --stock "$RECOVERY_STOCK" \
      --device-props "$RECOVERY_PROPS" \
      --haptic-firmware "$RECOVERY_HAPTIC" \
      --avb-key "$AVB_KEY" \
      --output "$RECOVERY_IMAGE" \
      --force \
      "${TOOL_EXTRA[@]}")"
  )
fi

if ! skipped boot-patch; then
  ARGS+=(
    --tool "$(tool_string boot-patch \
      --boot "$OTA_PACKAGE" \
      --resources "$BOOT_DIR" \
      --avb-key "$AVB_KEY" \
      --output "$BOOT_IMAGE" \
      --force \
      "${TOOL_EXTRA[@]}")"
  )
fi

# Forward caller args to build-gsi, minus --skip (our own option). --dry-run is
# understood by ota2fastboot as well, so keep it.
FORWARD_ARGS=()
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  case "${args[i]}" in
  --skip)
    ((i + 1 < ${#args[@]})) && ((i++)) || true
    ;;
  --skip=*) ;;
  --gsi-variant)
    ((i + 1 < ${#args[@]})) && ((i++)) || true
    ;;
  --gsi-variant=*) ;;
  *) FORWARD_ARGS+=("${args[i]}") ;;
  esac
done

exec ./dev/build-gsi.sh "${ARGS[@]}" "${FORWARD_ARGS[@]}"

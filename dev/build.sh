#!/usr/bin/env bash

# Build the fastboot package with a fixed OTA/GSI default.
#
# Any option of the same name passed to this script replaces the default, and
# a positional OTA directory replaces DEFAULT_PACKAGE.
#
# Tools under tools/ can run before the build. Pass one --tool per step, in
# order; each string starts with the tool name and is split like a shell
# command line (quotes and ~ are honoured, globbing and $VAR expansion are
# not):
#
#   build.sh --tool \
#     'font-patch --font ~/fonts/my-font.ttf --ota {package} --gsi {gsi} --output {overrides}' \
#     --output ./out/my-build
#
# Placeholders resolve to the values this build uses: {package}, {gsi},
# {overrides}, {output}. Tools keep their own options, so add --dry-run there
# when you only want to preview their work.

set -euo pipefail

ROOT_DIR="$(git rev-parse --show-toplevel)"
cd "$ROOT_DIR"

DEFAULT_PACKAGE="./.android/firmwares/update-full/PD2172F_EX_A_15.3.19.0.W30.V000L1-update-full"

DEFAULTS=(
  --gsi "./.android/gsi/cr-droid/crDroid-12.12-GSI_treble_arm64-ab-VANILLA-20260922.img"
  --overrides ./overrides
  --avb-key "$HOME/.config/iqoo-vivo-fastboot/avb.pem"
  --output "./out/PD2172F_EX_A_15.3.19.0.W30.V000L1-crdroid-gsi-vanilla-fastboot"
)

die() {
  printf 'build.sh: %s\n' "$*" >&2
  exit 2
}

# Split the command line into build arguments and tool steps.
BUILD_ARGS=()
TOOL_STRINGS=()

while (($#)); do
  case "$1" in
    --tool)
      (($# >= 2)) || die "--tool needs a command string"
      TOOL_STRINGS+=("$2")
      shift 2
      ;;
    --tool=*)
      TOOL_STRINGS+=("${1#--tool=}")
      shift
      ;;
    *)
      BUILD_ARGS+=("$1")
      shift
      ;;
  esac
done

# Options that consume a following value, read from ota2fastboot so the list
# cannot drift. Needed to tell a positional OTA directory from an option value.
mapfile -t VALUE_OPTIONS < <(
  python3 - <<'PY'
from ota2fastboot.cli import make_parser

for action in make_parser()._actions:
    if action.nargs != 0:
        for option in action.option_strings:
            print(option)
PY
)
((${#VALUE_OPTIONS[@]})) || die "cannot read the ota2fastboot options"

user_package=""
expect_value=0
for arg in "${BUILD_ARGS[@]}"; do
  if ((expect_value)); then
    expect_value=0
  elif [[ "$arg" == --*=* ]]; then
    continue
  elif [[ "$arg" == -* ]]; then
    for option in "${VALUE_OPTIONS[@]}"; do
      if [[ "$arg" == "$option" ]]; then
        expect_value=1
        break
      fi
    done
  else
    user_package="$arg"
  fi
done

user_has_option() {
  local flag="$1" arg
  shift
  for arg in "$@"; do
    if [[ "$arg" == "$flag" || "$arg" == "$flag="* ]]; then
      return 0
    fi
  done
  return 1
}

# Last occurrence wins, matching argparse.
option_value() {
  local flag="$1" i
  shift
  local -a args=("$@")
  for ((i = ${#args[@]} - 1; i >= 0; i--)); do
    if [[ "${args[i]}" == "$flag="* ]]; then
      printf '%s' "${args[i]#"$flag="}"
      return 0
    fi
    if [[ "${args[i]}" == "$flag" ]]; then
      printf '%s' "${args[i + 1]-}"
      return 0
    fi
  done
  return 1
}

ARGS=()
if [[ -z "$user_package" ]]; then
  ARGS+=("$DEFAULT_PACKAGE")
fi
for ((i = 0; i < ${#DEFAULTS[@]}; i += 2)); do
  option="${DEFAULTS[i]}"
  if ! user_has_option "$option" "${BUILD_ARGS[@]}"; then
    ARGS+=("$option" "${DEFAULTS[i + 1]}")
  fi
done
ARGS+=("${BUILD_ARGS[@]}")

declare -A PLACEHOLDERS=(
  [package]="${user_package:-$DEFAULT_PACKAGE}"
  [gsi]="$(option_value --gsi "${ARGS[@]}" || true)"
  [overrides]="$(option_value --overrides "${ARGS[@]}" || true)"
  [output]="$(option_value --output "${ARGS[@]}" || true)"
)

for raw in "${TOOL_STRINGS[@]}"; do
  mapfile -d '' -t tokens < <(
    python3 -c '
import os, shlex, sys

try:
    parts = shlex.split(sys.argv[1])
except ValueError as exc:
    sys.stderr.write(f"build.sh: cannot parse --tool string: {exc}\n")
    sys.exit(2)
sys.stdout.write("\0".join(os.path.expanduser(a) for a in parts))
' "$raw"
  )
  ((${#tokens[@]})) || die "empty --tool string"

  for ((i = 0; i < ${#tokens[@]}; i++)); do
    token="${tokens[i]}"
    for key in package gsi overrides output; do
      placeholder="{$key}"
      if [[ "$token" == *"$placeholder"* ]]; then
        [[ -n "${PLACEHOLDERS[$key]}" ]] ||
          die "$placeholder has no value in this build (pass --$key)"
        token="${token//"$placeholder"/"${PLACEHOLDERS[$key]}"}"
      fi
    done
    tokens[i]="$token"
  done

  name="${tokens[0]}"
  [[ "$name" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "invalid tool name: $name"
  [[ -x "tools/$name/$name" ]] || die "unknown tool: $name (no tools/$name/$name)"

  tool_args=("${tokens[@]:1}")
  printf '+ '
  printf '%q ' "tools/$name/$name" "${tool_args[@]}"
  printf '\n'
  "tools/$name/$name" "${tool_args[@]}" || die "tool $name failed"
done

printf '+ '
printf '%q ' python3 -m ota2fastboot "${ARGS[@]}"
printf '\n'

python3 -m ota2fastboot "${ARGS[@]}"

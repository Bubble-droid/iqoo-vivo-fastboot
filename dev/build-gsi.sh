#!/usr/bin/env bash

# Generic build wrapper for ota2fastboot.
#
# This script carries no machine-specific defaults.  Pass the OTA directory and
# every option explicitly, or keep a local wrapper that fills them in and calls
# this script (dev/build-device.sh is the worked example for one device).
#
# Tools under tools/ can run before the build. Pass one --tool per step, in
# order; each string starts with the tool name and is split like a shell
# command line (quotes and ~ are honoured, globbing and $VAR expansion are
# not):
#
#   build-gsi.sh /path/to/ota \
#     --gsi /path/to/system.img \
#     --avb-key ~/.config/iqoo-vivo-fastboot/avb.pem \
#     --tool \
#       'font-patch --font ~/fonts/my-font.ttf --ota {package} --gsi {gsi} --output {overrides}' \
#     --output ./build/out/fastboot/my-build
#
# Placeholders resolve to the values this build uses: {package}, {gsi},
# {overrides}, {output}. Tools keep their own options, so add --dry-run there
# when you only want to preview their work.

set -euo pipefail

ROOT_DIR="$(git rev-parse --show-toplevel)"
cd "$ROOT_DIR"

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

declare -A PLACEHOLDERS=(
  [package]="$user_package"
  [gsi]="$(option_value --gsi "${BUILD_ARGS[@]}" || true)"
  [overrides]="$(option_value --overrides "${BUILD_ARGS[@]}" || true)"
  [output]="$(option_value --output "${BUILD_ARGS[@]}" || true)"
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
printf '%q ' python3 -m ota2fastboot "${BUILD_ARGS[@]}"
printf '\n'

python3 -m ota2fastboot "${BUILD_ARGS[@]}"

#!/usr/bin/env bash
#
# Remove build outputs and caches that dev/ and tools/ can regenerate.
# Source files, original OTAs, GSI images, release staging and device backups
# are never removed.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT_DIR"

DRY_RUN=0
WITH_RESOURCES=0

usage() {
  cat <<'EOF'
Usage: dev/clean.sh [options]

Remove build outputs and caches that dev/ and tools/ can regenerate.

  -n, --dry-run    list what would be removed, delete nothing
  -r, --resources  also clean the regenerable inputs in resources
  -a, --all        same as --resources
  -h, --help       show this help

The default set is cheap to rebuild: build/, legacy package files, Python
caches, scratch directories and the KernelSU module dex/zip.

--resources additionally removes the inputs that dev/prepare-inputs.sh
downloads or derives, plus the images built from them. Only .nobackup and
boot-device-backup* files survive under resources/; re-fetch the rest
with ./dev/prepare-inputs.sh.

Never touched: .android/, .firmwares/, .agents/references/,
releases/, .agents/works/ plans and notes (only tmp/ is cleaned), and
any boot-device-backup* file under resources/.

--resources deletes files, so run --dry-run and read the list first.
EOF
}

for arg in "$@"; do
  case "$arg" in
  -n | --dry-run) DRY_RUN=1 ;;
  -r | --resources) WITH_RESOURCES=1 ;;
  -a | --all) WITH_RESOURCES=1 ;;
  -h | --help)
    usage
    exit 0
    ;;
  *)
    printf 'clean: unknown argument %s\n' "$arg" >&2
    exit 2
    ;;
  esac
done

TARGETS=()
declare -A SEEN=()

say() { printf '%s\n' "$*"; }

add_path() {
  local path="$1"
  [[ -e "$path" || -L "$path" ]] || return 0
  case "${path##*/}" in
  boot-device-backup* | .nobackup) return 0 ;;
  esac
  [[ -n "${SEEN[$path]:-}" ]] && return 0
  SEEN[$path]=1
  TARGETS+=("$path")
}

collect_out() {
  [[ -d build ]] || return 0
  say '--- build output ---'
  while IFS= read -r -d '' path; do
    add_path "$path"
  done < <(find build -mindepth 1 -maxdepth 1 -print0)
}

collect_legacy() {
  local path
  say '--- legacy package files ---'
  for path in firmware-update oem.txt device-info.txt; do
    add_path "$path"
  done
}

collect_caches() {
  local path
  say '--- caches ---'
  while IFS= read -r -d '' path; do
    add_path "$path"
  done < <(
    find . \
      \( -path ./.git -o -path ./.android -o -path ./.firmwares \
      -o -path ./.worktrees -o -path ./.agents/references \
      -o -path ./releases -o -path ./.agents/worktrees \
      -o -path ./.agents/others -o -path ./.agents/works \) -prune -o \
      \( -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache \
      -o -name .mypy_cache \) -type d -print0 -o \
      -name '*.py[co]' -type f -not -path '*/__pycache__/*' -print0
  )
  add_path dist
  while IFS= read -r -d '' path; do
    add_path "$path"
  done < <(find . -maxdepth 1 -name '*.egg-info' -type d -print0)
}

collect_scratch() {
  local path
  say '--- scratch directories ---'
  while IFS= read -r -d '' path; do
    add_path "$path"
  done < <(
    {
      find resources -mindepth 1 -maxdepth 1 -name '.fetch-*' -type d -print0 2>/dev/null || true
      find resources -mindepth 1 -maxdepth 2 -type d -name tmp -print0 2>/dev/null || true
      find .agents/works -mindepth 2 -maxdepth 2 -type d -name tmp -print0 2>/dev/null || true
    }
  )
}

collect_module_outputs() {
  local path
  say '--- KernelSU module build output ---'
  for path in \
    modules/kernelsu/pd2172f-udfps/dex/fpui.dex \
    modules/kernelsu/pd2172f-udfps/dex/autoenroll.jar \
    modules/kernelsu/pd2172f-udfps/daemon.pid \
    modules/kernelsu/pd2172f-udfps/daemon.log \
    modules/kernelsu/pd2172f-udfps/daemon.log.1 \
    modules/kernelsu/pd2172f-udfps/crash.log \
    modules/kernelsu/pd2172f-udfps/daemon.crashes \
    modules/kernelsu/pd2172f-display-color/dex/displaycolor.jar \
    modules/kernelsu/pd2172f-display-color/daemon.pid \
    modules/kernelsu/pd2172f-display-color/daemon.log \
    modules/kernelsu/pd2172f-display-color/daemon.log.1 \
    modules/kernelsu/pd2172f-display-color/crash.log \
    modules/kernelsu/pd2172f-display-color/daemon.crashes; do
    add_path "$path"
  done
  add_path modules/xposed/pd2172f-brightness/build
  add_path modules/xposed/pd2172f-battery/build
  while IFS= read -r -d '' path; do
    add_path "$path"
  done < <(
    find resources/udfps-fix -maxdepth 1 \
      -name 'pd2172f-udfps-*.zip' -type f -print0 2>/dev/null || true
    find resources/brightness-fix -maxdepth 1 \
      -name 'pd2172f-brightness-*.apk*' -type f -print0 2>/dev/null || true
    find resources/battery-fix -maxdepth 1 \
      -name 'pd2172f-battery-*.apk*' -type f -print0 2>/dev/null || true
    find resources/display-color-fix -maxdepth 1 \
      -name 'pd2172f-display-color-*.zip' -type f -print0 2>/dev/null || true
  )
}

collect_resources() {
  [[ -d resources ]] || return 0
  say '--- resources ---'
  # Collect files and symlinks only; empty directories are pruned after the
  # removal. Deleting a top-level directory would take a boot-device-backup*
  # file with it.
  while IFS= read -r -d '' path; do
    add_path "$path"
  done < <(
    find resources -mindepth 1 \
      \( -name .nobackup -o -name 'boot-device-backup*' \) -prune -o \
      ! -type d -print0
  )
}

collect_out
collect_legacy
collect_caches
collect_scratch
collect_module_outputs
((WITH_RESOURCES)) && collect_resources

if ((${#TARGETS[@]})); then
  TOTAL_KB=$(du -csk -- "${TARGETS[@]}" 2>/dev/null | tail -n 1 | cut -f1)
  TOTAL_KB=${TOTAL_KB:-0}
else
  TOTAL_KB=0
fi

for path in "${TARGETS[@]}"; do
  if ((DRY_RUN)); then
    printf 'would remove %s\n' "$path"
  else
    rm -rf -- "$path"
    printf 'removed %s\n' "$path"
  fi
done

if ((!DRY_RUN && WITH_RESOURCES)) && [[ -d resources ]]; then
  find resources -mindepth 1 -depth -type d -empty -delete
fi

if ((DRY_RUN)); then
  say "would free about $((TOTAL_KB / 1024)) MiB"
else
  say "freed about $((TOTAL_KB / 1024)) MiB"
fi

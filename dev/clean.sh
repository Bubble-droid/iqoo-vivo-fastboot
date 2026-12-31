#!/usr/bin/env bash
#
# Remove build outputs, scratch files and caches that dev/ and tools/ can
# regenerate. Original inputs (OTA, GSI, device backups) and release mirrors
# are never removed.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT_DIR"

DRY_RUN=0
WITH_RESOURCES=0

usage() {
  cat <<'EOF'
Usage: dev/clean.sh [options]

Remove build outputs, scratch files and caches that dev/ and tools/ can
regenerate.

  -n, --dry-run    list what would be removed, delete nothing
  -r, --resources  also clean the regenerable inputs
  -a, --all        same as --resources
  -h, --help       show this help

The default set is cheap to rebuild: build/out/, build/tmp/, legacy package
files at the repository root, and Python caches.

--resources additionally removes the inputs that dev/prepare-inputs.sh
downloads or derives under build/input/ (and the legacy resources/ tree).
build/input/android (OTA, GSI, fonts you placed there) and any .nobackup or
boot-device-backup* file survive; re-fetch the rest with
./dev/prepare-inputs.sh.

Never touched: build/input/android/, .android/, .firmwares/,
.agents/references/, releases/, .agents/works/ worklogs and records (only tmp/
is cleaned), and any backup file named above.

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

# Add every child of a directory except the preserved names. Used for build/input
# (where `android` is preserved) and for the legacy resources/ tree.
add_children_except() {
  local dir="$1" preserve="$2"
  [[ -d "$dir" ]] || return 0
  local path name
  while IFS= read -r -d '' path; do
    name="${path##*/}"
    if [[ -n "$preserve" && "$name" == "$preserve" ]]; then
      continue
    fi
    case "$name" in
    boot-device-backup* | .nobackup) continue ;;
    esac
    add_path "$path"
  done < <(find "$dir" -mindepth 1 -maxdepth 1 -print0)
}

collect_out() {
  say '--- build outputs ---'
  add_children_except build/out ""
  add_children_except build/tmp ""
  # Legacy layout wrote packages directly under build/.
  local path
  while IFS= read -r -d '' path; do
    [[ "${path##*/}" == out || "${path##*/}" == tmp || "${path##*/}" == input ]] && continue
    add_path "$path"
  done < <(find build -mindepth 1 -maxdepth 1 -print0 2>/dev/null || true)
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
      -o -path ./build/input/android -o -path ./.worktrees \
      -o -path ./.agents/references -o -path ./releases \
      -o -path ./.agents/worktrees -o -path ./.agents/others \
      -o -path ./.agents/works \) -prune -o \
      \( -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache \
      -o -name .mypy_cache \) -type d -print0 -o \
      -name '*.py[co]' -type f -not -path '*/__pycache__/*' -print0
  )
  add_path dist
  while IFS= read -r -d '' path; do
    add_path "$path"
  done < <(find . -maxdepth 1 -name '*.egg-info' -type d -print0)
}

collect_resources() {
  say '--- regenerable inputs ---'
  add_children_except build/input android
  # Legacy resources/ tree: keep backups in place, remove everything else.
  [[ -d resources ]] || return 0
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

if ((!DRY_RUN && WITH_RESOURCES)); then
  for dir in build/input resources; do
    [[ -d "$dir" ]] || continue
    find "$dir" -mindepth 1 -depth -type d -empty -delete
  done
fi

if ((DRY_RUN)); then
  say "would free about $((TOTAL_KB / 1024)) MiB"
else
  say "freed about $((TOTAL_KB / 1024)) MiB"
fi

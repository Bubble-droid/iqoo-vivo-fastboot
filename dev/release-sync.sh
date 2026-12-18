#!/usr/bin/env bash
# Sync a local release mirror to GitHub and retag it at the current HEAD.
#
# Mirror layout (under the repo root, which is ignored by git):
#   releases/<tag>/notes.md                    release body
#   releases/<tag>/assets/build/input/...      editable input tree, rooted at
#                                              the project directory
#
# The assets tree is packed at upload time into one deterministic archive:
#   <tag>.tar.gz, e.g. resources-v1.tar.gz
# whose members are exactly the `build/input/...` paths. A user downloads that
# single archive and extracts it at the project root.
#
# Usage:
#   dev/release-sync.sh <tag>                       # dry-run (default)
#   dev/release-sync.sh <tag> --apply               # actually write to GitHub
#
# `--apply` performs: build the archive, correct sha256 values in notes.md
# (archive digest + per-member table), sync assets (upload the archive, delete
# obsolete分散 assets), update the release notes, force-move the signed git tag
# to HEAD, push it, and set the release target commitish. Every write is printed
# before it runs. Requires: gh, git, sha256sum, python3.

set -euo pipefail

ROOT_DIR="$(git rev-parse --show-toplevel)"
cd "$ROOT_DIR"

say() { printf '%s\n' "$*" >&2; }
die() { printf 'release-sync: %s\n' "$*" >&2; exit 2; }

TAG="${1:-}"
[[ -n "$TAG" ]] || die "usage: $0 <tag> [--apply]"
APPLY=0
for a in "${@:2}"; do
  case "$a" in
    --apply) APPLY=1 ;;
    *) die "unknown option: $a" ;;
  esac
done

MIRROR="$ROOT_DIR/releases/$TAG"
ASSETS_DIR="$MIRROR/assets"
ARCHIVE_NAME="${TAG}.tar.gz"
ARCHIVE_DIR="$ROOT_DIR/build/tmp/release-sync"
ARCHIVE="$ARCHIVE_DIR/$ARCHIVE_NAME"
ARCHIVE_SCRIPT="$ROOT_DIR/dev/release-archive.py"

# The archive is scratch input for upload/verification only; remove it and
# any empty scratch directories when the script exits, including on error.
cleanup() {
  rm -f -- "$ARCHIVE"
  rmdir -- "$ARCHIVE_DIR" 2>/dev/null || true
  rmdir -- "$ROOT_DIR/build/tmp" 2>/dev/null || true
}
trap cleanup EXIT
[[ -d "$MIRROR" ]] || die "mirror not found: $MIRROR"
[[ -f "$MIRROR/notes.md" ]] || die "notes.md not found in $MIRROR"
[[ -d "$ASSETS_DIR" ]] || die "assets directory not found: $ASSETS_DIR"
[[ -f "$ARCHIVE_SCRIPT" ]] || die "archive script not found: $ARCHIVE_SCRIPT"

command -v gh >/dev/null || die "gh not found"
command -v sha256sum >/dev/null || die "sha256sum not found"
command -v python3 >/dev/null || die "python3 not found"

# Run a command, or only print it in dry-run mode. Quote each argument in the
# preview so messages with spaces read back as a copy-pasteable command.
preview() {
  python3 -c 'import shlex,sys; print(shlex.join(sys.argv[1:]))' "$@"
}
run() {
  if [[ "$APPLY" -eq 1 ]]; then
    say "+ $(preview "$@")"
    "$@"
  else
    say "(dry-run) $(preview "$@")"
  fi
}

# --- build the deterministic archive ---------------------------------------
say "== archive =="
python3 "$ARCHIVE_SCRIPT" create "$ASSETS_DIR" "$ARCHIVE"
ARCHIVE_SHA="$(python3 "$ARCHIVE_SCRIPT" sha256 "$ARCHIVE")"
say "  $ARCHIVE ($ARCHIVE_SHA)"
MEMBERS="$(python3 "$ARCHIVE_SCRIPT" members "$ARCHIVE")"
say "  members:"
while IFS= read -r line; do say "    $line"; done <<< "$MEMBERS"

# Verify the archive against the per-member sha256 table already in notes.md;
# this catches an out-of-sync notes tree before any write happens.
MEMBER_ARGS=()
while IFS= read -r pair; do
  [[ -n "$pair" ]] || continue
  MEMBER_ARGS+=("$pair")
done < <(python3 - "$MIRROR/notes.md" <<'PY'
import re, sys
line_re = re.compile(r'^\|\s*`([^`]+)`\s*\|\s*`([0-9a-f]{64})`\s*\|')
for line in open(sys.argv[1], encoding='utf-8'):
    m = line_re.match(line.rstrip('\n'))
    if m and m.group(1).startswith('build/input/'):
        print(f'{m.group(2)}  {m.group(1)}')
PY
)
python3 "$ARCHIVE_SCRIPT" verify "$ARCHIVE" "$ARCHIVE_SHA" "${MEMBER_ARGS[@]}" ||
  die "archive verification failed"
# --- current state -----------------------------------------------------------
HEAD_SHA="$(git rev-parse HEAD)"
REMOTE_TAG="$(git ls-remote --tags origin "refs/tags/$TAG" | awk '{print $1}' || true)"
git fetch origin --tags >/dev/null 2>&1 || true
LOCAL_TAG_COMMIT="$(git rev-parse "$TAG^{commit}" 2>/dev/null || echo '')"
gh release view "$TAG" >/dev/null 2>&1 || die "GitHub release not found: $TAG"

say "release: $TAG"
say "HEAD:    $HEAD_SHA"
say "tag -> commit: ${LOCAL_TAG_COMMIT:-<none>}"
say "remote tag: ${REMOTE_TAG:-<none>}"
say "mode:    $([[ "$APPLY" -eq 1 ]] && echo APPLY || echo dry-run)"
say ""

# --- notes -------------------------------------------------------------------
# Keep the archive sha256 and the per-member table in notes.md in sync with the
# real bytes. Only table rows (`| `name` | `sha256` | ...`) and the archive
# digest row are touched; provenance prose is left alone. With --apply the
# corrected notes are written back to notes.md before publishing.
say "== notes =="
sync_notes_sha() {
  python3 - "$MIRROR/notes.md" "$ARCHIVE_SHA" "$@" <<'PY'
import sys, re
notes, archive_sha = sys.argv[1], sys.argv[2]
write = '--write' in sys.argv[3:]
line_re = re.compile(r'^(\|\s*`([^`]+)`\s*\|\s*`)([0-9a-f]{64})(`\s*\|)')
changed = []
out = []
with open(notes, encoding='utf-8') as f:
    for line in f.read().split('\n'):
        m = line_re.match(line)
        if m:
            name = m.group(2)
            new = archive_sha if name.endswith('.tar.gz') else None
            if new and m.group(3) != new:
                changed.append((name, m.group(3), new))
                line = line_re.sub(lambda x: x.group(1) + new + x.group(4), line, count=1)
        out.append(line)

for name, old, new in changed:
    print(f'  ~ {name}: {old} -> {new}', file=sys.stderr)
if not changed:
    print('  = notes sha256 already in sync', file=sys.stderr)

if write and changed:
    with open(notes, 'w', encoding='utf-8') as f:
        f.write('\n'.join(out))
PY
}

if [[ "$APPLY" -eq 1 ]]; then
  sync_notes_sha --write
else
  sync_notes_sha
fi
run gh release edit "$TAG" --notes-file "$MIRROR/notes.md"
say ""

# --- assets ------------------------------------------------------------------
say "== assets =="
remote_assets=$(gh release view "$TAG" --json assets -q '.assets[].name' 2>/dev/null || true)

LOCAL_SHA="$ARCHIVE_SHA"
remote_line=$(gh release view "$TAG" --json assets \
  -q ".assets[] | select(.name==\"$ARCHIVE_NAME\") | .digest" 2>/dev/null || true)
remote_sha="${remote_line#sha256:}"
if [[ "$remote_sha" == "$LOCAL_SHA" ]]; then
  say "  = $ARCHIVE_NAME (unchanged)"
else
  say "  + $ARCHIVE_NAME (upload; local $LOCAL_SHA, remote ${remote_sha:-<none>})"
fi
run gh release upload "$TAG" "$ARCHIVE" --clobber

# Deletions: every remote asset other than the single archive is obsolete.
delete=()
while IFS= read -r r; do
  [[ -z "$r" ]] && continue
  [[ "$r" == "$ARCHIVE_NAME" ]] && continue
  say "  - $r (delete: superseded by $ARCHIVE_NAME)"
  delete+=("$r")
done <<< "$remote_assets"
for name in "${delete[@]}"; do
  run gh release delete-asset "$TAG" "$name" --yes
done
say ""

# --- tag ---------------------------------------------------------------------
say "== tag =="
if [[ "$LOCAL_TAG_COMMIT" == "$HEAD_SHA" ]]; then
  say "  = tag already at HEAD (commit $LOCAL_TAG_COMMIT)"
else
  say "  ! move tag $TAG from ${LOCAL_TAG_COMMIT:-<none>} to $HEAD_SHA"
fi
# Sign the tag (repo uses gpg.format=ssh with a preset signing key); -m avoids
# opening an editor in a non-interactive shell.
TAG_MESSAGE="${TAG_MESSAGE:-resources build inputs release $TAG}"
run git tag -s -m "$TAG_MESSAGE" -f "$TAG" "$HEAD_SHA"
run git push -f origin "refs/tags/$TAG"
run gh release edit "$TAG" --target "$HEAD_SHA"
say ""

if [[ "$APPLY" -eq 1 ]]; then
  say "done: release $TAG synced at $HEAD_SHA"
else
  say "dry-run only; pass --apply to write to GitHub"
fi

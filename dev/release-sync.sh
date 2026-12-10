#!/usr/bin/env bash
# Sync a local release mirror to GitHub and retag it at the current HEAD.
#
# Mirror layout (under the repo root, which is ignored by git):
#   releases/<tag>/notes.md                 release body
#   releases/<tag>/assets/<files>           files to publish as release assets
#
# Usage:
#   dev/release-sync.sh <tag>                       # dry-run (default)
#   dev/release-sync.sh <tag> --apply               # actually write to GitHub
#
# `--apply` performs: correct the sha256 values in notes.md's Assets table
# from the real asset bytes, sync assets (upload changed/new, delete obsolete),
# update the release notes, force-move the signed git tag to HEAD, push it, and
# set the release target commitish. Every write is printed before it runs.
# Requires: gh (authenticated), git, sha256sum.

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
[[ -d "$MIRROR" ]] || die "mirror not found: $MIRROR"
[[ -f "$MIRROR/notes.md" ]] || die "notes.md not found in $MIRROR"
[[ -d "$ASSETS_DIR" ]] || die "assets directory not found: $ASSETS_DIR"

command -v gh >/dev/null || die "gh not found"
command -v sha256sum >/dev/null || die "sha256sum not found"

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

# --- current state -----------------------------------------------------------
HEAD_SHA="$(git rev-parse HEAD)"
REMOTE_TAG="$(git ls-remote --tags origin "refs/tags/$TAG" | awk '{print $1}' || true)"
# Annotated tags point at a tag object; dereference to the commit for comparison.
git fetch origin --tags >/dev/null 2>&1 || true
LOCAL_TAG_COMMIT="$(git rev-parse "$TAG^{commit}" 2>/dev/null || echo '')"
gh release view "$TAG" >/dev/null 2>&1 || die "GitHub release not found: $TAG"

say "release: $TAG"
say "HEAD:    $HEAD_SHA"
say "tag -> commit: ${LOCAL_TAG_COMMIT:-<none>}"
say "remote tag: ${REMOTE_TAG:-<none>}"
say "mode:    $([[ "$APPLY" -eq 1 ]] && echo APPLY || echo dry-run)"
say ""

# --- assets list -------------------------------------------------------------
# Build lists: local files and current remote asset names.
local_assets=()
for f in "$ASSETS_DIR"/*; do
  [[ -f "$f" ]] || continue
  local_assets+=("$(basename "$f")")
done

# --- notes -------------------------------------------------------------------
# Keep the sha256 values in the Assets table in sync with the real asset bytes.
# Only table rows (`| `name` | `sha256` | ...`) are touched; prose sha256 mentions
# elsewhere in the notes are left alone. With --apply the corrected notes are
# written back to notes.md before publishing.
say "== notes =="
sync_notes_sha() {
  python3 - "$MIRROR/notes.md" "$ASSETS_DIR" "$@" <<'PY'
import sys, re, os, hashlib
notes, assets = sys.argv[1], sys.argv[2]
write = '--write' in sys.argv[3:]
sha_map = {}
for n in os.listdir(assets):
    p = os.path.join(assets, n)
    if not os.path.isfile(p):
        continue
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    sha_map[n] = h.hexdigest()

line_re = re.compile(r'^(\|\s*`([^`]+)`\s*\|\s*`)([0-9a-f]{64})(`\s*\|)')
changed = []
out = []
with open(notes, encoding='utf-8') as f:
    for line in f.read().split('\n'):
        m = line_re.match(line)
        if m and m.group(2) in sha_map:
            old, new = m.group(3), sha_map[m.group(2)]
            if old != new:
                changed.append((m.group(2), old, new))
                line = line_re.sub(lambda x: x.group(1) + new + x.group(4), line, count=1)
        out.append(line)

for name, old, new in changed:
    print(f'  ~ {name}: {old} -> {new} (notes sha256)', file=sys.stderr)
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

remote_assets=$(gh release view "$TAG" --json assets -q '.assets[].name' 2>/dev/null || true)

say "== assets =="
upload=()
for name in "${local_assets[@]}"; do
  path="$ASSETS_DIR/$name"
  local_sha="$(sha256sum "$path" | awk '{print $1}')"
  remote_line=$(gh release view "$TAG" --json assets \
    -q ".assets[] | select(.name==\"$name\") | .digest" 2>/dev/null || true)
  remote_sha="${remote_line#sha256:}"
  if [[ "$remote_sha" == "$local_sha" ]]; then
    say "  = $name (unchanged)"
  else
    say "  + $name (upload; local $local_sha, remote ${remote_sha:-<none>})"
    upload+=("$name")
  fi
done

# Deletions: remote assets not present in the mirror.
delete=()
while IFS= read -r r; do
  [[ -z "$r" ]] && continue
  found=0
  for l in "${local_assets[@]}"; do
    [[ "$r" == "$l" ]] && found=1 && break
  done
  if [[ "$found" -eq 0 ]]; then
    say "  - $r (delete: not in mirror)"
    delete+=("$r")
  fi
done <<< "$remote_assets"

for name in "${upload[@]}"; do
  run gh release upload "$TAG" "$ASSETS_DIR/$name" --clobber
done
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

#!/usr/bin/env bash
# Generate the local signing keys used by this repository.
#
# Two independent keys live under $XDG_CONFIG_HOME/iqoo-vivo-fastboot/:
#   - avb.pem / avb.avbpubkey : AVB image signing (RSA 2048, SHA256_RSA2048)
#   - gsi-adapt.p12 / .pass    : APK signing for gsi-adapt and Xposed modules
#
# Canonical metadata is derived from git (remote origin owner / project) and stored
# in identity.txt. user.name is only a fallback when no origin URL is present.
# Existing keys are backed up as *.bak.<timestamp> and never deleted. Regenerating
# the AVB key changes the public-key digest: every signed partition must be rebuilt
# and flashed together, and on the A15 GSI the old encrypted userdata must be erased
# (use `fastboot erase userdata`, not -w).

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/iqoo-vivo-fastboot"
AVB_KEY="$CONFIG_DIR/avb.pem"
AVB_PUB="$CONFIG_DIR/avb.avbpubkey"
KEYSTORE="$CONFIG_DIR/gsi-adapt.p12"
KEYPASS_FILE="$KEYSTORE.pass"
IDENTITY="$CONFIG_DIR/identity.txt"

DRY_RUN=0
FORCE=0
# The tools and ota2fastboot sign with SHA256_RSA2048, and avbtool rejects a key
# whose size does not match the algorithm. 2048 is therefore the compatible
# default; pass --avb-bits only when every signer is switched to match.
AVB_BITS=2048
ONLY="all"
OWNER=""
PROJECT=""
MODEL=""

usage() {
  cat <<'EOF'
Usage: dev/generate-keys.sh [options]

Generate the AVB key and APK signing keystore under
$XDG_CONFIG_HOME/iqoo-vivo-fastboot/ (default ~/.config/iqoo-vivo-fastboot/).

Options:
  -n, --dry-run       show what would be generated, write nothing
  -f, --force         regenerate keys that already exist (backed up first)
      --only KIND     generate only 'avb', 'keystore' or 'all' (default: all)
      --owner NAME    override the owner segment (default: GitHub owner from remote origin)
      --project NAME  override the project segment (default: git remote basename)
      --model NAME    override the model segment (recorded in identity.txt)
      --avb-bits N    AVB RSA key size (default: 2048, matching SHA256_RSA2048)
  -h, --help          show this help

Without --force, existing keys are left untouched. Any key that is generated
is first copied to <name>.bak.<timestamp>.
EOF
}

die() { printf 'error: %s\n' "$*" >&2; exit 2; }
say() { printf '%s\n' "$*"; }

while (($#)); do
  case "$1" in
  -n | --dry-run) DRY_RUN=1 ;;
  -f | --force) FORCE=1 ;;
  --owner) OWNER="${2:-}"; shift ;;
  --project) PROJECT="${2:-}"; shift ;;
  --model) MODEL="${2:-}"; shift ;;
  --avb-bits) AVB_BITS="${2:-}"; shift ;;
  --only) ONLY="${2:-}"; shift ;;
  -h | --help) usage; exit 0 ;;
  *) die "unknown option: $1" ;;
  esac
  shift
done

for tool in git openssl avbtool keytool; do
  command -v "$tool" >/dev/null || die "$tool not found"
done

case "$ONLY" in
all | avb | keystore) ;;
*) die "unknown --only value '$ONLY' (expected: all, avb, keystore)" ;;
esac

_git() { git -C "$ROOT_DIR" config --get "$1" 2>/dev/null || true; }
_normalize() { printf '%s\n' "$1" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/_/g; s/^_//; s/_$//'; }
_normalize_owner() { printf '%s\n' "$1" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]//g'; }

OWNER_RAW="${OWNER:-$(_git remote.origin.url | sed -E 's#.*[:/]([^/]+)/[^/]+(\.git)?$#\1#')}"
if [[ -z "$OWNER_RAW" ]]; then
  OWNER_RAW="$(_git user.name)"
fi
OWNER_RAW="${OWNER_RAW:-bubbledroid}"
PROJECT_RAW="${PROJECT:-$(_git remote.origin.url | sed -E 's#.*/([^/]+?)(\.git)?$#\1#; s/\.git$//')}"
PROJECT_RAW="${PROJECT_RAW:-iqoo-vivo-fastboot}"
OWNER_NORM="$(_normalize_owner "$OWNER_RAW")"
PROJECT_NORM="$(_normalize "$PROJECT_RAW")"
# Model: first segment of the first built-in profile name, with a stable fallback.
_PROFILE_JSON="$(find "$ROOT_DIR/tools/gsi-adapt/profiles" -mindepth 2 -maxdepth 2 -name profile.json 2>/dev/null | sort | head -1 || true)"
MODEL_NORM="$(_normalize "$MODEL")"
if [[ -z "$MODEL_NORM" && -n "$_PROFILE_JSON" && -f "$_PROFILE_JSON" ]]; then
  _PROFILE_NAME="$(grep -m1 '"name"' "$_PROFILE_JSON" | sed -E 's/.*"name"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/')"
  MODEL_NORM="$(_normalize "${_PROFILE_NAME%%-*}")"
fi
MODEL_NORM="${MODEL_NORM:-pd2172f}"
DN="CN=io.github.${OWNER_NORM}.${PROJECT_NORM}, O=${OWNER_RAW}, OU=${PROJECT_RAW}"

say "owner:   $OWNER_RAW -> $OWNER_NORM"
say "project: $PROJECT_RAW -> $PROJECT_NORM"
say "model:   $MODEL_NORM"
say "DN:      $DN"
say "config:  $CONFIG_DIR"
say ""

timestamp="$(date +%Y%m%d-%H%M%S)"

backup() {
  local file="$1"
  [[ -e "$file" ]] || return 0
  if ((DRY_RUN)); then
    say "(dry-run) cp -p \"$file\" \"${file}.bak.${timestamp}\""
  else
    cp -p "$file" "${file}.bak.${timestamp}"
    say "backed up ${file##*/} -> ${file##*/}.bak.${timestamp}"
  fi
}

mkdir_config() {
  if ((DRY_RUN)); then
    say "(dry-run) mkdir -p \"$CONFIG_DIR\" && chmod 700 \"$CONFIG_DIR\""
  else
    mkdir -p "$CONFIG_DIR"
    chmod 700 "$CONFIG_DIR"
  fi
}

gen_avb() {
  if [[ -f "$AVB_KEY" && $FORCE -eq 0 ]]; then
    say "avb.pem exists; keeping it (pass --force to regenerate)"
    return 0
  fi
  backup "$AVB_KEY"
  backup "$AVB_PUB"
  if ((DRY_RUN)); then
    say "(dry-run) generate AVB RSA ${AVB_BITS} key -> avb.pem, avb.avbpubkey"
    return 0
  fi
  openssl genrsa -out "$AVB_KEY" "$AVB_BITS"
  chmod 600 "$AVB_KEY"
  openssl rsa -in "$AVB_KEY" -check -noout >/dev/null
  avbtool extract_public_key --key "$AVB_KEY" --output "$AVB_PUB"
  say "generated avb.pem (RSA $AVB_BITS) and avb.avbpubkey"
  say "new public key sha1: $(sha1sum "$AVB_PUB" | cut -d' ' -f1)"
}

gen_keystore() {
  if [[ -f "$KEYSTORE" && $FORCE -eq 0 ]]; then
    say "gsi-adapt.p12 exists; keeping it (pass --force to regenerate)"
    return 0
  fi
  backup "$KEYSTORE"
  backup "$KEYPASS_FILE"
  if ((DRY_RUN)); then
    say "(dry-run) generate APK keystore -> gsi-adapt.p12, gsi-adapt.p12.pass"
    return 0
  fi
  rm -f "$KEYSTORE"
  local pass
  pass="$(openssl rand -base64 24)"
  printf '%s\n' "$pass" >"$KEYPASS_FILE"
  chmod 600 "$KEYPASS_FILE"
  keytool -genkeypair \
    -keystore "$KEYSTORE" -storetype PKCS12 \
    -storepass "$pass" -keypass "$pass" \
    -alias gsi-adapt -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "$DN" >/dev/null 2>&1 ||
    die "keytool failed to generate $KEYSTORE"
  chmod 644 "$KEYSTORE"
  say "generated gsi-adapt.p12 (DN: $DN)"
}

write_identity() {
  if ((DRY_RUN)); then
    say "(dry-run) write identity.txt"
    return 0
  fi
  local bits="unavailable"
  if [[ -f "$AVB_KEY" ]]; then
    bits="$(openssl rsa -in "$AVB_KEY" -noout -text 2>/dev/null |
      sed -n '1s/.*(\([0-9][0-9]*\) bit.*/\1/p')"
    bits="${bits:-unavailable}"
  fi
  cat >"$IDENTITY" <<EOF
# Local signing identity for iqoo-vivo-fastboot
# Generated by dev/generate-keys.sh on $(date -u +%Y-%m-%dT%H:%M:%SZ)
owner=$OWNER_RAW
owner_segment=$OWNER_NORM
project=$PROJECT_RAW
project_segment=$PROJECT_NORM
model=$MODEL_NORM
namespace=io.github.${OWNER_NORM}.${PROJECT_NORM}
keystore_dn=$DN
avb_key=$AVB_KEY
avb_key_bits=$bits
avb_public_key=$AVB_PUB
avb_public_key_sha256=$(sha256sum "$AVB_PUB" 2>/dev/null | cut -d' ' -f1 || echo unavailable)
EOF
  say "wrote identity.txt"
}

say "== generate keys =="
mkdir_config
case "$ONLY" in
all)
  gen_avb
  gen_keystore
  ;;
avb) gen_avb ;;
keystore) gen_keystore ;;
esac
write_identity
say ""
say "done. AVB key change requires a full set rebuild and reflash; see README."

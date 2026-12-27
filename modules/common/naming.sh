#!/usr/bin/env bash
# Derive the Java package namespace for modules from git metadata.
#
# Sourced by module build.sh scripts. Exposes:
#   MODULE_AUTHOR            raw owner name for module.prop (not normalized)
#   MODULE_NAMESPACE_OWNER   normalized owner for package names
#   MODULE_NAMESPACE_PREFIX  io.github.<owner>.<project>
#   xposed_package <feature>  -> <prefix>.xposed.<feature>fix.<model>
#   MODEL_SEGMENT             stable device prefix (default pd2172f)
#
# Override with NAMESPACE_OWNER / NAMESPACE_PROJECT / MODEL_SEGMENT.

_MODULE_NAMESPACE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_MODULE_REPO_ROOT="$(dirname "$(dirname "$_MODULE_NAMESPACE_DIR")")"

_module_git() {
  git -C "$_MODULE_REPO_ROOT" config --get "$1" 2>/dev/null || true
}

_module_normalize() {
  printf '%s\n' "$1" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/_/g; s/^_//; s/_$//'
}

_module_normalize_owner() {
  printf '%s\n' "$1" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]//g'
}

# Owner: from the GitHub owner in remote origin URL, user.name as fallback.
_NS_OWNER_RAW="$(_module_git remote.origin.url | sed -E 's#.*[:/]([^/]+)/[^/]+(\.git)?$#\1#')"
if [[ -z "$_NS_OWNER_RAW" ]]; then
  _NS_OWNER_RAW="$(_module_git user.name)"
fi
_NS_OWNER_RAW="${NAMESPACE_OWNER:-${_NS_OWNER_RAW:-bubbledroid}}"
MODULE_AUTHOR="$_NS_OWNER_RAW"
MODULE_NAMESPACE_OWNER="$(_module_normalize_owner "$_NS_OWNER_RAW")"

# Project: basename of remote origin URL (iqoo-vivo-fastboot -> iqoo_vivo_fastboot).
_NS_PROJECT_RAW="$(_module_git remote.origin.url | sed -E 's#.*/([^/]+?)(\.git)?$#\1#; s/\.git$//')"
_NS_PROJECT_RAW="${NAMESPACE_PROJECT:-${_NS_PROJECT_RAW:-iqoo-vivo-fastboot}}"
MODULE_NAMESPACE_PROJECT="$(_module_normalize "$_NS_PROJECT_RAW")"

MODULE_NAMESPACE_PREFIX="io.github.${MODULE_NAMESPACE_OWNER}.${MODULE_NAMESPACE_PROJECT}"
# Model: from modules/<class>/<model>/<feature> when nested, otherwise the
# first '-' segment of the module directory name (legacy flat layout). Override
# MODEL_SEGMENT explicitly if needed.
_MODULE_DIR_FOR_MODEL="${HERE:-$_MODULE_NAMESPACE_DIR}"
_MODULE_DIR_REL="${_MODULE_DIR_FOR_MODEL#"$_MODULE_REPO_ROOT"/}"
IFS='/' read -r -a _MODULE_DIR_PARTS <<<"$_MODULE_DIR_REL"
if [[ ${#_MODULE_DIR_PARTS[@]} -ge 4 && "${_MODULE_DIR_PARTS[0]}" == "modules" ]]; then
  _NS_MODEL_RAW="${_MODULE_DIR_PARTS[2]}"
else
  _CALLER_MODULE_NAME="${_MODULE_DIR_FOR_MODEL##*/}"
  _NS_MODEL_RAW="${_CALLER_MODULE_NAME%%-*}"
fi
if [[ -z "$_NS_MODEL_RAW" || "$_NS_MODEL_RAW" == "common" ]]; then
  _NS_MODEL_RAW="pd2172f"
fi
MODEL_SEGMENT="$(_module_normalize "${MODEL_SEGMENT:-$_NS_MODEL_RAW}")"

xposed_package() {
  printf '%s.xposed.%sfix.%s\n' \
    "$MODULE_NAMESPACE_PREFIX" "$(_module_normalize "$1")" "$MODEL_SEGMENT"
}

module_namespace_summary() {
  printf 'owner=%s project=%s model=%s prefix=%s\n' \
    "$MODULE_NAMESPACE_OWNER" "$MODULE_NAMESPACE_PROJECT" \
    "$MODEL_SEGMENT" "$MODULE_NAMESPACE_PREFIX"
}

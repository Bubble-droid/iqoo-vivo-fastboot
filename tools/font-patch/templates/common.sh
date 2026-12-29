#!/system/bin/sh
# Shared helpers for font-patch generated module scripts.

sha256_file() {
    if command -v sha256sum >/dev/null 2>&1; then
        _fp_out=$(sha256sum "$1" 2>/dev/null) || return 1
    elif [ -x /system/bin/sha256sum ]; then
        _fp_out=$(/system/bin/sha256sum "$1" 2>/dev/null) || return 1
    else
        return 1
    fi
    printf '%s\n' "${_fp_out%% *}"
}

write_sha_record() {
    _fp_root="$1"
    _fp_font="$2"
    _fp_sha="$3"
    _fp_sum=$(sha256_file "$_fp_root/$_fp_font") || return 1
    _fp_target="$_fp_root/$_fp_sha"
    _fp_tmp="$_fp_target.tmp.$$"
    if printf '%s\n' "$_fp_sum" > "$_fp_tmp" 2>/dev/null; then
        if ! mv -f "$_fp_tmp" "$_fp_target" 2>/dev/null; then
            rm -f "$_fp_tmp" 2>/dev/null
            return 1
        fi
    else
        rm -f "$_fp_tmp" 2>/dev/null
        return 1
    fi
    return 0
}

read_sha_record() {
    _fp_file="$1/$2"
    if [ -f "$_fp_file" ]; then
        cat "$_fp_file" 2>/dev/null || true
    fi
}

link_font_targets() {
    _fp_root="$1"
    _fp_font_rel="$2"
    _fp_list_rel="$3"
    _fp_list_path="$_fp_root/$_fp_list_rel"
    [ -f "$_fp_list_path" ] || return 1
    _fp_tab=$(printf '\t')
    _fp_count=0
    while IFS= read -r _fp_line || [ -n "$_fp_line" ]; do
        [ -n "$_fp_line" ] || continue
        _fp_target="$_fp_line"
        _fp_font_rel_line="$_fp_font_rel"
        case "$_fp_line" in
            *"$_fp_tab"*)
                _fp_target="${_fp_line%%"$_fp_tab"*}"
                _fp_font_rel_line="${_fp_line#*"$_fp_tab"}"
                ;;
        esac
        [ -n "$_fp_target" ] || return 1
        [ -n "$_fp_font_rel_line" ] || return 1
        case "$_fp_target" in
            /*|..|../*|*/..|*/../*|*//*|*\\*)
                return 1
                ;;
        esac
        case "$_fp_font_rel_line" in
            /*|..|../*|*/..|*/../*|*//*|*\\*)
                return 1
                ;;
        esac
        _fp_font_src="$_fp_root/$_fp_font_rel_line"
        [ -f "$_fp_font_src" ] || return 1
        _fp_dest="$_fp_root/$_fp_target"
        _fp_dir="${_fp_dest%/*}"
        mkdir -p "$_fp_dir" || return 1
        if [ -e "$_fp_dest" ] || [ -L "$_fp_dest" ]; then
            rm -f "$_fp_dest" || return 1
        fi
        ln "$_fp_font_src" "$_fp_dest" || return 1
        _fp_count=$((_fp_count + 1))
    done < "$_fp_list_path"
    [ "$_fp_count" -gt 0 ] || return 1
    LINK_COUNT=$_fp_count
    return 0
}

_fp_sha_records_body() {
    _fp_root="$1"
    _fp_files_path="$2"
    _fp_seen=0
    while IFS= read -r _fp_font_rel || [ -n "$_fp_font_rel" ]; do
        [ -n "$_fp_font_rel" ] || continue
        case "$_fp_font_rel" in
            /*|..|../*|*/..|*/../*|*//*|*\\*)
                return 1
                ;;
        esac
        _fp_font_path="$_fp_root/$_fp_font_rel"
        [ -f "$_fp_font_path" ] || return 1
        _fp_sum=$(sha256_file "$_fp_font_path") || return 1
        [ -n "$_fp_sum" ] || return 1
        printf '%s\t%s\n' "$_fp_sum" "$_fp_font_rel" || return 1
        _fp_seen=$((_fp_seen + 1))
    done < "$_fp_files_path"
    [ "$_fp_seen" -gt 0 ] || return 1
    return 0
}

write_sha_records() {
    _fp_root="$1"
    _fp_files_rel="$2"
    _fp_sha="$3"
    _fp_files_path="$_fp_root/$_fp_files_rel"
    [ -f "$_fp_files_path" ] || return 1
    _fp_body=$(_fp_sha_records_body "$_fp_root" "$_fp_files_path") || return 1
    [ -n "$_fp_body" ] || return 1
    _fp_target="$_fp_root/$_fp_sha"
    _fp_tmp="$_fp_target.tmp.$$"
    if printf '%s\n' "$_fp_body" > "$_fp_tmp" 2>/dev/null; then
        if ! mv -f "$_fp_tmp" "$_fp_target" 2>/dev/null; then
            rm -f "$_fp_tmp" 2>/dev/null
            return 1
        fi
    else
        rm -f "$_fp_tmp" 2>/dev/null
        return 1
    fi
    return 0
}

check_sha_records() {
    _fp_root="$1"
    _fp_files_rel="$2"
    _fp_sha="$3"
    _fp_files_path="$_fp_root/$_fp_files_rel"
    _fp_saved_path="$_fp_root/$_fp_sha"
    [ -f "$_fp_files_path" ] || return 1
    [ -f "$_fp_saved_path" ] || return 1
    _fp_current=$(_fp_sha_records_body "$_fp_root" "$_fp_files_path") || return 1
    _fp_stored=$(cat "$_fp_saved_path" 2>/dev/null) || return 1
    [ -n "$_fp_stored" ] || return 1
    [ "$_fp_current" = "$_fp_stored" ]
}

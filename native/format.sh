#!/usr/bin/env bash
set -euo pipefail
compiler=$1
formatter=$2
shift 2
check=0
dialect=auto
target=
manifest=()
workspace=0
selected=
files=()

usage() {
    printf '%s\n' 'usage: ailang fmt [--check] [--target TARGET] [--dialect script|packet|probe|core] [source.ail ...|-]' \
        '       ailang fmt [--check] [--target TARGET] [--workspace|-p package] [--manifest-path ailang.toml]' >&2
    exit 2
}

while (( $# )); do
    case $1 in
        --check) (( !check )) || usage; check=1 ;;
        --target)
            (( $# >= 2 )) && [[ -z $target && -n $2 ]] || usage
            target=$2
            shift
            ;;
        --dialect)
            (( $# >= 2 )) && [[ $dialect == auto ]] || usage
            shift
            case $1 in script|packet|probe|core) dialect=$1 ;; *) usage ;; esac
            ;;
        --manifest-path)
            (( $# >= 2 && ${#manifest[@]} == 0 )) && [[ -n $2 ]] || usage
            manifest=(--manifest-path "$2")
            shift
            ;;
        --workspace) (( !workspace )) && [[ -z $selected ]] || usage; workspace=1 ;;
        -p)
            (( $# >= 2 && !workspace )) && [[ -z $selected && -n $2 ]] || usage
            selected=$2
            workspace=1
            shift
            ;;
        --) shift; files+=("$@"); break ;;
        -) files+=(-) ;;
        -*) usage ;;
        *) files+=("$1") ;;
    esac
    shift
done

if (( ${#files[@]} )); then
    (( !workspace && ${#manifest[@]} == 0 )) || usage
elif [[ $dialect != auto ]]; then
    usage
fi

if [[ -n $target ]]; then "$compiler" --require-target known --target "$target" > /dev/null; fi

work=$(mktemp -d)
replacement=
cleanup() {
    if [[ -n $replacement ]]; then rm -f -- "$replacement"; fi
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 2' HUP INT TERM

if (( ${#files[@]} == 1 )) && [[ ${files[0]} == - ]]; then
    cat > "$work/input"
    "$formatter" "$dialect" "$work/input" '<stdin>' > "$work/output" || exit 2
    if (( !check )); then cat "$work/output"; exit 0; fi
    if cmp -s -- "$work/input" "$work/output"; then exit 0; fi
    printf '%s\n' '<stdin>'
    exit 1
fi

for file in "${files[@]}"; do [[ $file != - ]] || usage; done
status=0
workspace_root=
workspace_target=
patterns=()
workspace_patterns=()
package_patterns=()
declare -A visited=()

format_file() {
    local source=$1
    if [[ ${visited["$source"]+set} ]]; then return; fi
    visited["$source"]=1
    if [[ ! -f $source || -L $source ]]; then
        printf '%s: expected a regular source file\n' "$source" >&2
        status=2
        return
    fi
    if ! cat -- "$source" > "$work/input" || ! "$formatter" "$dialect" "$work/input" "$source" > "$work/output"; then
        status=2
        return
    fi
    if cmp -s -- "$work/input" "$work/output"; then return; fi
    if (( check )); then
        printf '%s\n' "$source"
        if (( !status )); then status=1; fi
        return
    fi

    if ! replacement=$(mktemp --tmpdir="$(dirname -- "$source")" .ailang-fmt.XXXXXX); then
        status=2
        return
    fi
    if ! cat -- "$work/output" > "$replacement" || ! chmod --reference="$source" -- "$replacement"; then
        status=2
    elif [[ -L $source ]] || ! cmp -s -- "$source" "$work/input"; then
        printf '%s: source changed during formatting\n' "$source" >&2
        status=2
    elif ! mv -fT -- "$replacement" "$source"; then
        status=2
    fi
    rm -f -- "$replacement"
    replacement=
}

read_patterns() {
    local file=$1 pattern
    patterns=()
    if [[ ! -f $file ]]; then return; fi
    while IFS= read -r pattern || [[ -n $pattern ]]; do
        pattern=${pattern%$'\r'}
        if [[ -n $pattern && $pattern != \#* ]]; then patterns+=("${pattern%/}"); fi
    done < "$file"
}

matches_pattern() {
    local path=$1 pattern
    shift
    for pattern do
        if [[ $path == $pattern || $path == $pattern/* ]]; then return 0; fi
    done
    return 1
}

ignored_file() {
    local path=$1 root=$2
    if [[ -n $workspace_root ]] && matches_pattern "${path#"$workspace_root"/}" "${workspace_patterns[@]}"; then
        return 0
    fi
    matches_pattern "${path#"$root"/}" "${package_patterns[@]}"
}

scan_directory() {
    local root=$1 file
    read_patterns "$root/.ailangfmtignore"
    package_patterns=("${patterns[@]}")
    find "$root" -mindepth 1 \( -type d \( -name .git -o -name target -o -name '.ailang-*' \
        -o -exec test '{}' = "$workspace_target" \; -o -exec test -f '{}/ailang.toml' \; \) -prune \) \
        -o -type f -name '*.ail' -print0 | LC_ALL=C sort -z > "$work/files"
    while IFS= read -r -d '' file; do
        if ! ignored_file "$file" "$root"; then format_file "$file"; fi
    done < "$work/files"
}

read_extra_paths() {
    local configured=$workspace_root/.ailangfmtpaths entry path
    if [[ ! -f $configured ]]; then return; fi
    while IFS= read -r entry || [[ -n $entry ]]; do
        entry=${entry%$'\r'}
        if [[ -z $entry || $entry == \#* ]]; then continue; fi
        if [[ $entry == /* || /$entry/ == */../* || -L $workspace_root/$entry ]] \
            || ! path=$(realpath -e -- "$workspace_root/$entry") || [[ $path != "$workspace_root/"* ]]; then
            printf '%s: invalid workspace source path %s\n' "$configured" "$entry" >&2
            status=2
            continue
        fi
        if [[ $path == "$workspace_target" || $path == "$workspace_target/"* ]] \
            || matches_pattern "$entry" "${workspace_patterns[@]}"; then continue; fi
        if [[ -d $path ]]; then scan_directory "$path"; else format_file "$path"; fi
    done < "$configured"
}

format_workspace() {
    local workspace_manifest name member found=0
    "$compiler" --workspace --package-location "${manifest[@]}" > "$work/location" || exit 2
    {
        IFS= read -r -d '' workspace_manifest
        IFS= read -r -d '' workspace_root
    } < "$work/location"
    "$compiler" --workspace-files --manifest-path "$workspace_manifest" > "$work/members" || exit 2
    read_patterns "$workspace_root/.ailangfmtignore"
    workspace_patterns=("${patterns[@]}")
    {
        IFS= read -r -d '' workspace_target
        while IFS= read -r -d '' name; do
            IFS= read -r -d '' member
            if [[ -z $selected || $selected == "$name" ]]; then
                found=1
                scan_directory "$(dirname -- "$member")"
            fi
        done
    } < "$work/members"
    if (( !found )); then printf 'unknown workspace package %s\n' "$selected" >&2; exit 2; fi
    if [[ -z $selected ]]; then read_extra_paths; fi
}

if (( ${#files[@]} )); then
    for file in "${files[@]}"; do format_file "$file"; done
elif (( workspace )); then
    format_workspace
else
    "$compiler" --package-location "${manifest[@]}" > "$work/location" || exit 2
    {
        IFS= read -r -d '' package_manifest
        IFS= read -r -d '' package_root
    } < "$work/location"
    if "$compiler" --workspace --package-location --manifest-path "$package_manifest" > /dev/null 2>&1; then
        manifest=(--manifest-path "$package_manifest")
        format_workspace
    else
        scan_directory "$package_root"
    fi
fi
exit "$status"

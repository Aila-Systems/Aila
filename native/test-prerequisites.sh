# Sourced by live example checks after changing to the repository root.
skip_example_check() {
    printf 'SKIP %s (%s)\n' "$1" "$2" >&2
    exit 77
}

require_example_commands() {
    example=$1
    shift
    for dependency do
        command -v "$dependency" >/dev/null 2>&1 || skip_example_check "$example" "missing $dependency"
    done
}

require_example_network() {
    require_example_commands "$1" unshare ip python3 bwrap
    if ! unshare --user --map-root-user --net ip link set lo up >/dev/null 2>&1; then
        skip_example_check "$1" 'cannot create an isolated user and network namespace'
    fi
}

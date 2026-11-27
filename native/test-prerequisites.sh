# Sourced by example checks after changing to the repository root.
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

require_example_pkg_config() {
    example=$1
    shift
    require_example_commands "$example" pkg-config
    for module do
        pkg-config --exists "$module" || skip_example_check "$example" "missing development package for pkg-config module $module"
    done
}

require_example_loopback() {
    if ! python3 -c 'import socket; sock = socket.socket(); sock.bind(("127.0.0.1", 0))' 2>/dev/null; then
        skip_example_check "$1" 'cannot bind an IPv4 loopback socket'
    fi
}

record_example_profile() {
    if [ -n "${AILANG_REFERENCE_PROFILES:-}" ]; then
        printf '%s\t%s\n' "$1" "$2" >> "$AILANG_REFERENCE_PROFILES"
    fi
}

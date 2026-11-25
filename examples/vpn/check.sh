#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
level=${1:-native}
case "$level" in
    native|kernel|acceptance|browser|https|all) ;;
    *) printf '%s\n' 'usage: check.sh [native|kernel|acceptance|browser|https|all]' >&2; exit 2 ;;
esac

results=target/vpn/verification
mkdir -p "$results"
failed=0
run_check() {
    name=$1
    shift
    log=$results/$name.log
    if "$@" > "$log" 2>&1; then
        printf 'PASS %s %s\n' "$name" "$log"
    else
        printf 'FAIL %s %s\n' "$name" "$log" >&2
        cat "$log" >&2
        failed=1
    fi
}

if [ "$level" = native ] || [ "$level" = all ]; then
    run_check compiler-and-io sh native/check.sh
    run_check http sh examples/vpn/check-probe.sh loopback
    run_check audit sh examples/vpn/check-probe.sh audit
    run_check auth sh examples/vpn/check-probe.sh auth
fi
if [ "$level" = kernel ] || [ "$level" = all ]; then
    run_check netlink sh native/check-netlink.sh
    run_check controller sh examples/vpn/check-probe.sh controller-ipc
    run_check native-wireguard sh examples/vpn/check-probe.sh native-control
    run_check reconciliation sh examples/vpn/check-probe.sh config
fi
if [ "$level" = acceptance ] || [ "$level" = all ]; then
    run_check single-client sh examples/vpn/check-probe.sh wireguard
    run_check two-clients sh examples/vpn/check-probe.sh admin
    run_check pending-and-audit-failure sh examples/vpn/check-probe.sh admin-failure
fi
if [ "$level" = browser ] || [ "$level" = all ]; then
    run_check browser sh examples/vpn/check-probe.sh browser
fi
if [ "$level" = https ] || [ "$level" = all ]; then
    run_check https sh examples/vpn/check-probe.sh https
fi
exit "$failed"

#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
output=${1:-target/vpn}
sh examples/vpn/build-controller.sh "$output/vpn-controller"
sh examples/vpn/build-admin.sh "$output/vpn-admin"
sh examples/vpn/build-probe.sh "$output/vpn-probe"

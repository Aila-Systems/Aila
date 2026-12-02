#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project=$PWD
compiler=$(realpath "${1:-target/native/ailac}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

mkdir -p "$work/package/src"
manifest=$work/package/aila.toml
cat > "$manifest" <<'TOML'
[package]
name = "owned-sockets"
version = "0.1.0"
mode = "safe"
TOML
cat > "$work/package/src/main.aila" <<'AILA'
import { appendBytes, bufferByteAt, bufferLength, clearBuffer, freeze } from "std/bytes";
import { tcp4, udp4, unixStream, parseIpv4, bindIpv4, bindUnix, listen, accept, connectIpv4,
    connectUnix, finishConnect, localPort, waitSocket, shutdownWrite, sendBytes, sendToIpv4,
    receiveInto, receiveFromIpv4, sendDatagram, receiveDatagram, close } from "std/socket";

function readable(use socket: Socket) {
    if (waitSocket(use socket, 1, 2000) === 0) { fail(); }
}

function tcpConnect(use socket: Socket, address, port) {
    if (!connectIpv4(use socket, address, port)) {
        if (waitSocket(use socket, 4, 2000) === 0) { fail(); }
        finishConnect(use socket);
    }
}

function takeBytes(use socket: Socket, required) -> Bytes {
    const buffer = Buffer.bytes(required);
    while (bufferLength(use buffer) < required) {
        readable(use socket);
        if (receiveInto(use socket, use buffer, required - bufferLength(use buffer)) === 0) { fail(); }
    }
    return freeze(give buffer);
}

function exchange(take socket: Socket) -> Socket {
    const tooSmall = Buffer.bytes(1);
    readable(use socket);
    try { receiveInto(use socket, use tooSmall, 2); fail(); }
    catch (error) { if (error !== -2101) { throw error; } }
    if (bufferLength(use tooSmall) !== 0 || takeBytes(use socket, 4) !== Bytes("ping")) { fail(); }
    if (sendBytes(use socket, Bytes("[pong]"), 1, 4) !== 4) { fail(); }
    return give socket;
}

function echo(take socket: Socket) -> Socket {
    match spawn exchange(give socket) {
        Started(task) { return join(give task); }
        NotStarted(error, restored) {
            if (error !== -1014) { throw error; }
            return exchange(give restored);
        }
    }
}

function failsWhileOwning(take socket: Socket) { throw 73; }

const loopback = parseIpv4(Bytes("127.0.0.1"));
if (loopback !== 2130706433) { fail(); }
try { parseIpv4(Bytes("127.0.256.1")); fail(); }
catch (error) { if (error !== -22) { throw error; } }

const listener = tcp4();
try { bindIpv4(use listener, loopback, 65536); fail(); }
catch (error) { if (error !== -22) { throw error; } }
bindIpv4(use listener, loopback, 0);
listen(use listener, 4);
if (waitSocket(use listener, 1, 0) !== 0) { fail(); }
const port = localPort(use listener);
const client = tcp4();
tcpConnect(use client, loopback, port);
readable(use listener);
const accepted = accept(use listener);

match spawn echo(give accepted) {
    Started(task) {
        try { sendBytes(use client, Bytes("extra"), 1, 5); fail(); }
        catch (error) { if (error !== -2101) { throw error; } }
        if (sendBytes(use client, Bytes("ping"), 0, 4) !== 4) { fail(); }
        const returned = join(give task);
        if (takeBytes(use client, 4) !== Bytes("pong")) { fail(); }
        if (sendBytes(use client, Bytes("!"), 0, 1) !== 1 || takeBytes(use returned, 1) !== Bytes("!")) { fail(); }
        shutdownWrite(use returned);
        readable(use client);
        const eof = Buffer.bytes(1);
        if (receiveInto(use client, use eof, 1) !== 0 || close(give returned) !== 0) { fail(); }
    }
    NotStarted(error, restored) { throw error; }
}
if (close(give client) !== 0) { fail(); }

const secondClient = tcp4();
tcpConnect(use secondClient, loopback, port);
readable(use listener);
const second = accept(use listener);
match spawn failsWhileOwning(give second) {
    Started(task) {
        try { join(give task); fail(); } catch (error) { if (error !== 73) { throw error; } }
    }
    NotStarted(error, restored) { throw error; }
}
readable(use secondClient);
const eof = Buffer.bytes(1);
if (receiveInto(use secondClient, use eof, 1) !== 0 || close(give secondClient) !== 0 || close(give listener) !== 0) { fail(); }

const sender = udp4();
const receiver = udp4();
bindIpv4(use sender, loopback, 0);
bindIpv4(use receiver, loopback, 0);
const senderPort = localPort(use sender);
const receiverPort = localPort(use receiver);
try { sendBytes(use sender, Bytes("invalid"), 0, 1); fail(); }
catch (error) { if (error !== -93) { throw error; } }
if (sendToIpv4(use sender, Bytes("[abcd]"), 1, 4, loopback, receiverPort) !== 4) { fail(); }
readable(use receiver);
const prefix = Buffer.bytes(2);
try { receiveFromIpv4(use receiver, use prefix, 3); fail(); }
catch (error) { if (error !== -2101) { throw error; } }
const packet = receiveFromIpv4(use receiver, use prefix, 2);
if (packet.address !== loopback || packet.port !== senderPort || packet.size !== 4 || packet.copied !== 2
    || freeze(give prefix) !== Bytes("ab")) { fail(); }
if (sendToIpv4(use sender, Bytes(""), 0, 0, loopback, receiverPort) !== 0) { fail(); }
readable(use receiver);
const empty = Buffer.bytes(0);
const datagram = receiveFromIpv4(use receiver, use empty, 0);
if (datagram.size !== 0 || datagram.copied !== 0 || datagram.port !== senderPort) { fail(); }
if (!connectIpv4(use sender, loopback, receiverPort) || !connectIpv4(use receiver, loopback, senderPort)) { fail(); }
const outgoing = Buffer.bytes(5);
const incoming = Buffer.bytes(2);
appendBytes(use outgoing, Bytes("<abc>"));
try { sendDatagram(use sender, use outgoing, 1, 5); fail(); }
catch (error) { if (error !== -2101) { throw error; } }
if (sendDatagram(use sender, use outgoing, 1, 3) !== 3) { fail(); }
readable(use receiver);
if (receiveDatagram(use receiver, use incoming, 2) !== 3 || bufferLength(use incoming) !== 2
    || bufferByteAt(use incoming, 0) !== 97 || bufferByteAt(use incoming, 1) !== 98) { fail(); }
clearBuffer(use incoming);
if (sendDatagram(use sender, use outgoing, 5, 0) !== 0) { fail(); }
readable(use receiver);
if (receiveDatagram(use receiver, use incoming, 2) !== 0 || bufferLength(use incoming) !== 0
    || close(give sender) !== 0 || close(give receiver) !== 0) { fail(); }

const unixListener = unixStream();
try { bindUnix(use unixListener, Bytes("a\0b")); fail(); }
catch (error) { if (error !== -22) { throw error; } }
bindUnix(use unixListener, Bytes("echo.sock"));
listen(use unixListener, 2);
const unixClient = unixStream();
if (!connectUnix(use unixClient, Bytes("echo.sock"))) {
    if (waitSocket(use unixClient, 4, 2000) === 0) { fail(); }
    finishConnect(use unixClient);
}
readable(use unixListener);
const peer = accept(use unixListener);
if (sendBytes(use unixClient, Bytes("unix"), 0, 4) !== 4 || takeBytes(use peer, 4) !== Bytes("unix")
    || close(give peer) !== 0 || close(give unixClient) !== 0 || close(give unixListener) !== 0) { fail(); }
write("owned sockets ok\n");
AILA

status=0
"$compiler" --check --manifest-path "$manifest" 2> "$work/error" || status=$?
[ "$status" = 2 ]
grep -Fq "SAFE003 adapter must be named in [package].trusted-adapters 'std/socket'" "$work/error"
printf '%s\n' 'trusted-adapters = ["std/bytes", "std/socket"]' >> "$manifest"
AILAC="$compiler" "$project/native/aila" build --manifest-path "$manifest" 2> "$work/build"
grep -Fxq 'Trusted adapter: std/socket' "$work/build"
[ "$("$compiler" --adapters --manifest-path "$manifest")" = 'std/socket' ]
unshare --user --map-root-user --net sh -eu -c '
    ip link set lo up
    cd "$1"
    timeout 12 ./target/debug/owned-sockets
' sh "$work/package" > "$work/output"
grep -Fxq 'owned sockets ok' "$work/output"

reject() {
    diagnostic=$1
    cat > "$work/package/src/main.aila"
    status=0
    "$compiler" --check --manifest-path "$manifest" 2> "$work/error" || status=$?
    [ "$status" = 2 ]
    grep -Fq "$diagnostic" "$work/error"
}

reject "SAFE002 standard library export has no safe interface 'tcpSocket'" <<'AILA'
import { tcpSocket } from "std/net";
tcpSocket();
AILA
reject "SAFE002 standard library export has no safe interface 'httpInitOwned'" <<'AILA'
import { httpInitOwned } from "std/http";
AILA
reject "OWN001 a resource needs use or give and an owner for each result 'Socket'" <<'AILA'
const socket = Socket(4);
AILA
reject "OWN007 resource is not live on every path to this operation 'socket'" <<'AILA'
import { tcp4, close, localPort } from "std/socket";
const socket = tcp4();
close(give socket);
localPort(use socket);
AILA
printf '%s\n' 'Owned TCP, UDP and Unix sockets, bounded transfers and worker ownership verified.'

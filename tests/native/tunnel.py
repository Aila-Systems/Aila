"""Check the AILang packet format and route real traffic through two TUN peers."""

import contextlib
import json
from pathlib import Path
import selectors
import socket
import struct
import subprocess
import sys
import time

from http_probe import command, serve_probe


DEVICE = "ailt0"
TUN_A = "10.90.0.1"
TUN_B = "10.90.0.2"
PORT_A = 41000
PORT_B = 41001


def peer_args(binary, enter, local, port, peer, peer_port):
    return [*enter, str(binary), DEVICE, local, str(port), peer, str(peer_port)]


@contextlib.contextmanager
def tunnel_peer(binary, enter, local, port, peer, peer_port):
    with subprocess.Popen(peer_args(binary, enter, local, port, peer, peer_port), stderr=subprocess.PIPE) as process:
        try:
            with selectors.DefaultSelector() as ready:
                ready.register(process.stderr, selectors.EVENT_READ)
                assert ready.select(4), "AILang tunnel did not report readiness"
                diagnostic = process.stderr.readline()
            assert diagnostic == b"tunnel ready\n", diagnostic
            yield
            assert process.poll() is None, process.stderr.read()
        finally:
            process.terminate()
            process.wait(4)


@contextlib.contextmanager
def client_namespace():
    with subprocess.Popen(["unshare", "--net", "sleep", "infinity"]) as process:
        try:
            child = Path(f"/proc/{process.pid}/ns/net")
            parent = Path("/proc/self/ns/net").readlink()
            deadline = time.monotonic() + 3
            while child.readlink() == parent:
                assert time.monotonic() < deadline, "cannot enter client network namespace"
                time.sleep(0.01)
            yield process.pid
        finally:
            process.terminate()
            process.wait(4)


def configure_tun(enter, local, peer):
    command(*enter, "ip", "address", "add", local, "peer", peer + "/32", "dev", DEVICE)
    command(*enter, "ip", "link", "set", DEVICE, "mtu", "1400", "up")
    assert f"dev {DEVICE}".encode() in command(*enter, "ip", "-4", "route", "get", peer)


def ipv4_udp(destination_port, payload):
    """An IPv4 UDP packet with no UDP checksum, for the positive format check."""
    udp = struct.pack("!HHHH", 46000, destination_port, 8 + len(payload), 0) + payload
    source = socket.inet_aton(TUN_B)
    destination = socket.inet_aton(TUN_A)
    head = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 1, 0, 64, 17, 0, source, destination)
    checksum = sum(struct.unpack("!10H", head))
    while checksum > 0xFFFF:
        checksum = (checksum & 0xFFFF) + (checksum >> 16)
    return head[:10] + struct.pack("!H", 0xFFFF - checksum) + head[12:] + udp


def frame(packet):
    return struct.pack("!4sBBH", b"AILT", 1, 0, len(packet)) + packet


def check_format(binary):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as expected_peer, \
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other_peer:
        expected_peer.bind(("127.0.0.2", PORT_B))
        expected_peer.settimeout(2)
        other_peer.bind(("127.0.0.2", 0))
        with tunnel_peer(binary, [], "127.0.0.1", PORT_A, "127.0.0.2", PORT_B):
            configure_tun([], TUN_A, TUN_B)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as inside:
                inside.bind((TUN_A, 0))
                inside.settimeout(2)
                packet = ipv4_udp(inside.getsockname()[1], b"should be dropped")
                encoded = frame(packet)
                oversized = frame(ipv4_udp(inside.getsockname()[1], bytes(1372))) + b"\0"
                endpoint = ("127.0.0.1", PORT_A)
                malformed = [
                    b"", encoded[:7], b"FAIL" + encoded[4:], encoded[:4] + b"\x02" + encoded[5:],
                    encoded[:5] + b"\x01" + encoded[6:], encoded[:7] + b"\x00" + encoded[8:],
                    oversized, frame(bytes([0x44]) + packet[1:]),
                    frame(packet[:2] + b"\x00\x14" + packet[4:]),
                ]
                for invalid in malformed:
                    expected_peer.sendto(invalid, endpoint)
                other_peer.sendto(encoded, endpoint)
                expected_peer.sendto(frame(ipv4_udp(inside.getsockname()[1], b"expected packet")), endpoint)
                data, sender = inside.recvfrom(200)
                assert data == b"expected packet" and sender == (TUN_B, 46000), data
                inside.settimeout(0.1)
                try:
                    extra, _ = inside.recvfrom(200)
                except TimeoutError:
                    pass
                else:
                    raise AssertionError(("unexpected packet admitted", extra))

                inside.sendto(b"outbound packet", (TUN_B, 46000))
                outgoing, sender = expected_peer.recvfrom(1500)
                assert sender == endpoint
                assert outgoing[:6] == b"AILT\x01\x00"
                assert int.from_bytes(outgoing[6:8], "big") == len(outgoing) - 8
                assert outgoing[8] >> 4 == 4 and outgoing.endswith(b"outbound packet")
            duplicate = subprocess.run(
                peer_args(binary, [], "127.0.0.1", 41002, "127.0.0.2", PORT_B),
                capture_output=True, timeout=3,
            )
            assert duplicate.returncode == 2 and b"create TUN interface failed, errno 16" in duplicate.stderr
    print("AILT framing, rejected datagrams, endpoint filtering and exclusive TUN ownership verified.")


def check_traffic(work, binary):
    with client_namespace() as pid:
        client = ["nsenter", "--target", str(pid), "--net"]
        command("ip", "link", "add", "under-a", "type", "veth", "peer", "name", "under-b")
        command("ip", "link", "set", "under-b", "netns", str(pid))
        command("ip", "address", "add", "192.0.2.1/30", "dev", "under-a")
        command("ip", "link", "set", "under-a", "up")
        command(*client, "ip", "address", "add", "192.0.2.2/30", "dev", "under-b")
        command(*client, "ip", "link", "set", "under-b", "up")
        with tunnel_peer(binary, [], "192.0.2.1", PORT_A, "192.0.2.2", PORT_B), \
                tunnel_peer(binary, client, "192.0.2.2", PORT_B, "192.0.2.1", PORT_A):
            configure_tun([], TUN_A, TUN_B)
            configure_tun(client, TUN_B, TUN_A)
            command(*client, "ping", "-n", "-c", "1", "-W", "2", "-M", "do", "-s", "1372", TUN_A)
            command("ping", "-n", "-c", "1", "-W", "2", TUN_B)
            (work / "config").write_text("ready\n")
            with serve_probe(work, TUN_A, DEVICE) as port:
                request = [
                    *client, "curl", "--noproxy", "*", "--silent", "--fail", "--max-time", "3",
                    f"http://{TUN_A}:{port}/status",
                ]
                assert json.loads(command(*request)) == {"tunnel": "ready"}
                request[-1] = f"http://192.0.2.1:{port}/status"
                outside = subprocess.run(request, capture_output=True, timeout=5)
                assert outside.returncode in (7, 28) and not outside.stdout
        for enter in ([], client):
            link = subprocess.run([*enter, "ip", "link", "show", "dev", DEVICE], capture_output=True, timeout=3)
            assert link.returncode != 0 and b"does not exist" in link.stderr
    print("Two native AILang peers carried bidirectional ping and HTTP through TUN over UDP.")


if __name__ == "__main__":
    try:
        root = Path(sys.argv[1])
        image = root / "ail-tunnel"
        command("ip", "link", "set", "lo", "up")
        check_format(image)
        check_traffic(root, image)
    except subprocess.CalledProcessError as error:
        print(error.stderr.decode(errors="replace"), file=sys.stderr)
        raise

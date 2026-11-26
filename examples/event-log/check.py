from pathlib import Path
import subprocess
import sys


program, journal = sys.argv[1:]
path = Path(journal)


def call(*args):
    return subprocess.run([program, *args], capture_output=True, timeout=8)


def succeeds(args, expected):
    result = call(*args)
    assert result.returncode == 0 and not result.stderr, result
    assert result.stdout == expected, result


initial = b"1\t305\t11\n"
succeeds(("append", journal, "305", "11"), initial)
prefix = path.read_bytes()
assert prefix.startswith(b"AILTR\x01")
succeeds(("append", journal, "305", "-1"), b"2\t305\t-1\n")
succeeds(("append", journal, "42", "-9223372036854775808"), b"3\t42\t-9223372036854775808\n")
whole = path.read_bytes()
assert whole.startswith(prefix) and len(whole) == len(prefix) * 3
succeeds(("replay", journal), initial + b"2\t305\t-1\n3\t42\t-9223372036854775808\n")


def rejects_image(image, error, replay_prefix):
    damaged = path.with_suffix(".damaged.ailtr")
    damaged.write_bytes(image)
    append = call("append", str(damaged), "9", "1")
    assert append.returncode == 2 and not append.stdout, append
    assert f"uncaught exception: {error}\n".encode() in append.stderr, append
    assert damaged.read_bytes() == image
    replay = call("replay", str(damaged))
    assert replay.returncode == 2 and replay.stdout == replay_prefix, replay
    assert f"uncaught exception: {error}\n".encode() in replay.stderr, replay


rejects_image(whole[:-1], -2001, initial + b"2\t305\t-1\n")
second_position = len(prefix) * 2 - 36 + 4
bad_order = whole[:second_position] + (4).to_bytes(8, "little") + whole[second_position + 8:]
rejects_image(bad_order, -74, initial)
print("PASS event-log: synced file replay, ordered positions, correlation and damaged tails preserved on append failure")

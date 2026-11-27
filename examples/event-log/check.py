from pathlib import Path
import subprocess
import sys


program, journal = sys.argv[1:]
path = Path(journal)


def call(*args, data=None):
    return subprocess.run([program, *args], input=data, capture_output=True, timeout=8)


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
    batch = call("append-batch", str(damaged), data=b"9\t1\n10\t2\n")
    assert batch.returncode == 2 and not batch.stdout, batch
    assert f"uncaught exception: {error}\n".encode() in batch.stderr, batch
    assert damaged.read_bytes() == image
    replay = call("replay", str(damaged))
    assert replay.returncode == 2 and replay.stdout == replay_prefix, replay
    assert f"uncaught exception: {error}\n".encode() in replay.stderr, replay


rejects_image(whole[:-1], -2001, initial + b"2\t305\t-1\n")
second_position = len(prefix) * 2 - 36 + 4
bad_order = whole[:second_position] + (4).to_bytes(8, "little") + whole[second_position + 8:]
rejects_image(bad_order, -74, initial)

batch_path = path.with_suffix(".batch.ailtr")
empty = call("append-batch", str(batch_path), data=b"")
assert empty.returncode == 0 and not empty.stdout and not batch_path.exists(), empty
bad = call("append-batch", str(batch_path), data=b"not a correlation\n")
assert bad.returncode == 2 and not bad.stdout and not batch_path.exists(), bad
batch_path.write_bytes(whole)
data = b"".join(f"{index % 10}\t{-index}\n".encode() for index in range(1000))
appended = b"".join(f"{index + 4}\t{index % 10}\t{-index}\n".encode() for index in range(1000))
batch = call("append-batch", str(batch_path), data=data)
assert batch.returncode == 0 and batch.stdout == appended and not batch.stderr, batch.stderr
assert batch_path.read_bytes().startswith(whole)

tail = b"1004\t-9223372036854775808\t9223372036854775807\n1005\t2\t3\n"
batch = call("append-batch", str(batch_path), data=b"-9223372036854775808\t9223372036854775807\r\n2\t3")
assert batch.returncode == 0 and batch.stdout == tail and not batch.stderr, batch
partial = call("append-batch", str(batch_path), data=b"2\t4\ninvalid\n2\t5\n")
assert partial.returncode == 2 and partial.stdout == b"1006\t2\t4\n", partial
succeeds(("replay", str(batch_path)),
         initial + b"2\t305\t-1\n3\t42\t-9223372036854775808\n" + appended + tail + partial.stdout)
print("PASS event-log: synced single and batch append, ordered restart, correlation and damaged tails preserved")

import json
import os
import resource
import select
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread


program = sys.argv[1]
header = b"id,note\r\n"
records = '1,"ёж,кот"\r\n2,"он сказал ""да"""\r\n3,"a\nb"\r\n'.encode()
expected = [
    {"id": "1", "note": "ёж,кот"},
    {"id": "2", "note": 'он сказал "да"'},
    {"id": "3", "note": "a\nb"},
]

help_run = subprocess.run([program, "-h"], capture_output=True)
assert help_run.returncode == 0 and help_run.stdout == b"usage: csv-json [file|-] [--out path]\n"
missing_value = subprocess.run([program, "--out"], capture_output=True)
assert missing_value.returncode == 2 and not missing_value.stdout and b"usage: csv-json" in missing_value.stderr

for chunk in range(1, 8):
    with subprocess.Popen([program, "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        fixture = header + records
        for offset in range(0, len(fixture), chunk):
            os.write(child.stdin.fileno(), fixture[offset : offset + chunk])
        child.stdin.close()
        assert json.load(child.stdout) == expected, chunk
        assert child.wait() == 0

malformed = header + records[:-3]
child = subprocess.run([program], input=malformed, capture_output=True)
assert child.returncode == 2, child
assert f"CSV error at record 4, field 2, byte {len(malformed)}\n".encode() in child.stderr, child.stderr
assert not child.stdout, child.stdout

with TemporaryDirectory(prefix="csv atomic ") as directory:
    path = Path(directory)
    target = path / "result.json"
    target.write_bytes(b"old")
    child = subprocess.run([program, f"--out={target}"], input=header + records, capture_output=True)
    assert child.returncode == 0 and not child.stdout and not child.stderr, child
    saved = target.read_bytes()
    assert json.loads(saved) == expected

    input_file = path / "corrupt csv"
    input_file.write_bytes(header + records * 300 + b'4,"unfinished')
    child = subprocess.run([program, input_file, "--out", target], capture_output=True)
    assert child.returncode == 2 and not child.stdout, child
    assert b"CSV error at record 902, field 2, byte " in child.stderr, child.stderr
    assert target.read_bytes() == saved
    assert not list(path.glob(".ailang-tmp-*")), list(path.iterdir())

    link = path / "link.json"
    link.symlink_to(target.name)
    child = subprocess.run([program, "--out", link], input=header, capture_output=True)
    assert child.returncode == 0 and not link.is_symlink(), child
    assert link.read_bytes() == b"[]" and target.read_bytes() == saved

    occupied = path / "existing directory"
    occupied.mkdir()
    child = subprocess.run([program, "--out", occupied], input=header, capture_output=True)
    assert child.returncode == 2 and occupied.is_dir(), child
    assert not list(path.glob(".ailang-tmp-*")), list(path.iterdir())


def limit_address_space():
    limit = 64 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


encoded = b",".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() for row in expected)
encoded = encoded.replace(b"\\n", b"\\u000a")
input_batch = records * 1000
output_batch = (encoded + b",") * 1000
with subprocess.Popen([program], stdin=subprocess.PIPE, stdout=subprocess.PIPE, preexec_fn=limit_address_space) as child:
    output_started = Event()

    def feed():
        try:
            with child.stdin:
                child.stdin.write(header)
                child.stdin.write(input_batch)
                child.stdin.flush()
                output_started.wait()
                for _ in range(99):
                    child.stdin.write(input_batch)
        except BrokenPipeError:
            pass  # the consumer reports a short output and the program's exit status

    producer = Thread(target=feed)
    producer.start()
    try:
        assert select.select([child.stdout], [], [], 30)[0], "output must start while stdin is still open"
        assert child.stdout.read(1) == b"[", "missing array start"
        output_started.set()
        for batch in range(100):
            wanted = output_batch if batch < 99 else output_batch[:-1] + b"]"
            assert child.stdout.read(len(wanted)) == wanted, f"output differs in batch {batch + 1}"
        assert not child.stdout.read(1), "bytes after the array"
        assert child.wait() == 0
    finally:
        if child.poll() is None:
            child.kill()
        output_started.set()
        producer.join()

print("PASS csv-json: 1–7 byte blocks, atomic output and rollback, streaming 300000 objects under 64 MiB address space")

"""Reproducible properties for the compiler, JSON, AILTR and Packet replay."""

import json
import os
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp


SEED = int(os.environ.get("AILANG_TEST_SEED", "20261126"), 0)
CASES = int(os.environ.get("AILANG_FUZZ_CASES", "64"))
if CASES < 1:
    sys.exit("AILANG_FUZZ_CASES must be positive")
RNG = random.Random(SEED)
CLI = Path("native/ailang").resolve()
ARTIFACTS = Path("target/property-failures").resolve()
TRACE_SCHEMA = '''
record Coordinates schema "property.coordinates" version 1 { x @1: i64, y @2: i64 }
record Fix schema "property.fix" version 1 { key @1: i64, point @2: Coordinates }
'''


def command(*args, data=None):
    return subprocess.run(args, input=data, capture_output=True, timeout=30)


def save_failure(name, index, data, problem, minimized=None):
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=f"{name}-", dir=ARTIFACTS))
    (directory / "input").write_bytes(data)
    if minimized is not None:
        (directory / "reduced-input").write_bytes(minimized)
    (directory / "report.json").write_text(json.dumps({
        "property": name, "seed": SEED, "cases": CASES, "case": index, "problem": str(problem),
    }, ensure_ascii=False, indent=2) + "\n")
    raise AssertionError(f"{name} case {index}, seed {SEED}: {problem}; saved in {directory}")


def compile_image(source, image):
    result = command(CLI, "compile", source, image)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return image


def json_value(depth=0):
    choices = [None, True, False, RNG.randrange(-(2**63), 2**63),
               ''.join(RNG.choices('Aé\n\t\0🙂"\\', k=RNG.randrange(20)))]
    if depth < 4:
        choices.extend([lambda: [json_value(depth + 1) for _ in range(RNG.randrange(6))],
                        lambda: {f"{i}🙂": json_value(depth + 1) for i in range(RNG.randrange(6))}])
    result = RNG.choice(choices)
    return result() if callable(result) else result


def check_json(root):
    image = compile_image("tests/native/json-roundtrip.ail", root / "json-roundtrip")
    for index in range(CASES):
        value = {"payload": json_value(), "unicode🙂": json_value()}
        original = json.dumps(value, ensure_ascii=index % 2 == 0).encode()
        try:
            first = command(image, data=original)
            assert first.returncode == 0, first.stderr
            assert json.loads(first.stdout) == value, first.stdout
            second = command(image, data=first.stdout)
            assert second.returncode == 0 and second.stdout == first.stdout, second
        except (AssertionError, ValueError, subprocess.TimeoutExpired) as problem:
            save_failure("json-roundtrip", index, original, problem)

        malformed = RNG.choice([original[:-1], original + b"!", b'"' + original[:8] + b'\xff"'])
        try:
            rejected = command(image, data=malformed)
            assert rejected.returncode == 0 and rejected.stdout == b"invalid\n", rejected
        except (AssertionError, subprocess.TimeoutExpired) as problem:
            save_failure("json-malformed", index, malformed, problem)


def compiler_result(source, data):
    source.write_bytes(data)
    try:
        result = command(os.environ["AILANGC"], "--check", "--diagnostics=json", source)
        if result.returncode == 0:
            return None
        if result.returncode != 2:
            return f"unexpected compiler exit status {result.returncode}: {result.stderr!r}"
        records = [json.loads(line) for line in result.stderr.splitlines()]
        if not records or any(record["severity"] != "error" or not record["code"] for record in records):
            return f"incomplete compiler diagnostic: {records!r}"
    except (KeyError, ValueError, subprocess.TimeoutExpired) as problem:
        return str(problem)
    return None


def reduce_bytes(data, fails):
    parts = 2
    while data:
        size = (len(data) + parts - 1) // parts
        for index in range(0, len(data), size):
            candidate = data[:index] + data[index + size:]
            if fails(candidate):
                data = candidate
                parts = max(2, parts - 1)
                break
        else:
            if size == 1:
                return data
            parts = min(len(data), parts * 2)
    return data


def check_compiler(root):
    source = root / "mutated.ail"
    basis = b'function choose(a, b) { if (a > b) { return a; } return b; }\nwrite(choose(4, 9) + 48);\n'
    alphabet = b'(){}[]+-/*"\r\n\t@,;!012AZ_\x00\x80\xff'
    for index in range(CASES):
        payload = bytearray(basis)
        for _ in range(RNG.randint(1, 12)):
            pos = RNG.randrange(len(payload) + 1)
            payload[pos:pos + RNG.randrange(4)] = RNG.choices(alphabet, k=RNG.randrange(4))
        data = bytes(payload)
        problem = compiler_result(source, data)
        if problem is not None:
            reduced = reduce_bytes(data, lambda candidate: compiler_result(source, candidate) is not None)
            save_failure("compiler-malformed", index, data, problem, reduced)


def check_trace(root):
    reader = root / "read-trace.ail"
    reader.write_text(TRACE_SCHEMA + 'while (trace.more()) { trace.write(trace.read(Fix)); }\n')
    receiver = compile_image(reader, root / "read-trace")
    writer = root / "write-trace.ail"
    frames = []
    for i in range(CASES):
        x, y = RNG.randint(-10000, 10000), RNG.randint(-10000, 10000)
        frames.append(f'trace.write(Fix {{ key: {i}, point: Coordinates {{ x: {x}, y: {y} }} }});\n')
    writer.write_text(TRACE_SCHEMA + ''.join(frames))
    emitted = command(compile_image(writer, root / "write-trace"))
    assert emitted.returncode == 0 and emitted.stdout.startswith(b"AILTR"), emitted
    try:
        copied = command(receiver, data=emitted.stdout)
        assert copied.returncode == 0 and copied.stdout == emitted.stdout, copied
    except (AssertionError, subprocess.TimeoutExpired) as problem:
        save_failure("trace-roundtrip", 0, emitted.stdout, problem)

    writer.write_text(TRACE_SCHEMA + frames[0])
    one = command(compile_image(writer, root / "write-one"))
    assert one.returncode == 0 and len(one.stdout) > 8, one
    for index, data in enumerate([one.stdout[:1], one.stdout[:-1], b"X" + one.stdout[1:]]):
        try:
            rejected = command(receiver, data=data)
            assert rejected.returncode == 2 and not rejected.stdout and b"-2001" in rejected.stderr, rejected
        except (AssertionError, subprocess.TimeoutExpired) as problem:
            save_failure("trace-malformed", index, data, problem)


def minutes(value):
    return f"{value // 60:02}:{value % 60:02}"


def check_packet(root):
    trace = root / "packet.trace"
    rows = []
    expected = []
    last = -1
    position = ""
    for index in range(max(CASES, 2)):
        measured = RNG.randrange(24 * 60)
        received = (measured + RNG.randrange(1, 60)) % (24 * 60)
        event = f"{minutes(measured)} {minutes(received)} P{index}"
        rows.append(event)
        action = "ignored"
        if measured > last:
            action = "updated" if index else "initial position"
            last, position = measured, event
        expected.append(f"  event {index + 1}: {event} -> {position} ({action})")
    expected.append(f"program: position_stays_fresh PASSED ON TRACE ({len(rows) - 1} checked)")
    data = ('\n'.join(rows) + '\n').encode()
    trace.write_bytes(data)
    try:
        report = command(CLI, "run", "examples/packet/position.ail", trace)
        assert report.returncode == 0, report.stderr
        actual = report.stdout.decode().splitlines()[1:]
        assert actual == expected, next(((a, b) for a, b in zip(actual, expected) if a != b), len(actual))
    except (AssertionError, ValueError, subprocess.TimeoutExpired) as problem:
        save_failure("position-stays-fresh", 0, data, problem)


with TemporaryDirectory(prefix="ailang properties ") as temporary:
    root = Path(temporary)
    check_json(root)
    check_compiler(root)
    check_trace(root)
    check_packet(root)

print(f"JSON and trace round-trips, malformed inputs and Packet freshness passed (seed {SEED}, {CASES} cases).")

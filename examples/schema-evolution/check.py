import subprocess
import sys


program = sys.argv[1]
old_expected = b'{"temperatureTenths":230,"unitCode":1}\n'
current_expected = b'{"temperatureTenths":-12,"unitCode":7}\n'
migration = b"migration sensor.reading@1->2:toTenths\n"


def call(mode, data=b""):
    return subprocess.run([program, mode], input=data, capture_output=True, timeout=12)


def succeeds(mode, data=b"", expected=None, diagnostic=b""):
    result = call(mode, data)
    assert result.returncode == 0, (mode, result)
    assert result.stderr == diagnostic, (mode, result.stderr)
    if expected is not None:
        assert result.stdout == expected, (mode, result.stdout)
    return result.stdout


def rejects(mode, data, error):
    result = call(mode, data)
    assert result.returncode == 2 and not result.stdout, (mode, result)
    assert f"uncaught exception: {error}\n".encode() in result.stderr, (mode, result.stderr)
    assert b"migration " not in result.stderr, (mode, result.stderr)


older = succeeds("write-native")
assert older.startswith(b"AILTR\x01")
succeeds("write-stream", expected=older)
current = succeeds("write-native-current")
succeeds("write-stream-current", expected=current)
reordered = older[:-24] + older[-12:] + older[-24:-12]

for method in ("read-native", "read-stream"):
    succeeds(method, older, old_expected, migration)
    succeeds(method, reordered, old_expected, migration)
    succeeds(method, current, current_expected)
    rejects(method, succeeds("write-unknown"), -2002)
    rejects(method, succeeds("write-changed"), -2002)
    rejects(method, older[:-1], -2001)
    rejects(method, older[:-12] + older[-24:-12], -2001)
    rejects(method, older[:-12] + bytes([99, 0, 0, 0]) + older[-8:], -2001)

succeeds("read-json", b'{"unitCode":7,"temperatureTenths":-12}', current_expected)
augmented = b'{"unitCode":7,"later":{"a":[{"temperatureTenths":999}]},"temperatureTenths":-12}'
rejects("read-json", augmented, -2111)
succeeds("read-json-ignore", augmented, current_expected)
rejects("read-json-ignore", b'{"unitCode":7,"later":[1,],"temperatureTenths":-12}', -22)
rejects("read-json", b'{"temperatureTenths":12,"unitCode":7,"unitCode":9}', -17)
rejects("read-json-ignore", b'{"other":1,"other":2,"temperatureTenths":12,"unitCode":7}', -17)
rejects("read-json", b'{"temperatureTenths":null,"unitCode":7}', -2110)
rejects("read-json", b'{"temperatureTenths":9}', -61)
rejects("read-json", b'{"temperatureTenths":12,"unitCode":7} null', -22)
print("PASS schema-evolution: native-equivalent AILTR, same migration with single-byte reads and retries, typed JSON field policies")

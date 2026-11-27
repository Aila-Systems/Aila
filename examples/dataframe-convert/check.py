#!/usr/bin/env python3
import csv
import io
import itertools
import json
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


FORMATS = ("csv", "delimited", "jsonl", "xml", "binary")
READINGS = [("T7", 20), ("T8", 0), ("001", 65535)]
URI = "{urn:ailang:telemetry}"


def rows(data, kind):
    if kind == "csv":
        header, *values = csv.reader(io.StringIO(data.decode("utf-8")))
        assert header == ["sensor", "raw"]
        return [(key, int(value)) for key, value in values]
    if kind == "delimited":
        return [(key, int(value)) for key, value in
                (line.split("   ") for line in data.decode("utf-8").splitlines())]
    if kind == "jsonl":
        values = [json.loads(line) for line in data.splitlines()]
        for value in values:
            assert type(value["sensor"]) is str and type(value["raw"]) is int
        return [(value["sensor"], value["raw"]) for value in values]
    if kind == "xml":
        root = ET.fromstring(data)
        assert root.tag == URI + "readings"
        assert all(row.tag == URI + "reading" for row in root)
        return [(row.attrib["sensor"], int(row.findtext(URI + "raw"))) for row in root]
    result = []
    offset = 0
    while offset < len(data):
        size = data[offset]
        offset += 1
        key = data[offset:offset + size].decode("utf-8")
        offset += size
        value, = struct.unpack_from("<H", data, offset)
        offset += 2
        result.append((key, value))
    assert offset == len(data)
    return result


def convert(program, source, target, source_path, target_path, check=True):
    return subprocess.run(
        [program, source, target, source_path, target_path],
        check=check, capture_output=True, timeout=20,
    )


def main():
    program = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="ailang-dataframe-") as temporary:
        work = Path(temporary)
        for kind in FORMATS:
            path = work / kind
            convert(program, "memory", kind, "-", path)
            assert rows(path.read_bytes(), kind) == READINGS, kind
        assert (work / "binary").read_bytes().startswith(bytes.fromhex("02 54 37 14 00"))
        output = work / "conversion"
        for source, target in itertools.permutations(FORMATS, 2):
            convert(program, source, target, work / source, output)
            assert rows(output.read_bytes(), target) == READINGS, (source, target)

        for kind in FORMATS:
            reported = subprocess.run([program, "explain", kind, work / kind], check=True,
                                      capture_output=True, timeout=20)
            snapshots = [json.loads(line) for line in reported.stdout.splitlines()]
            assert [item["status"] for item in snapshots] == ["pending", "known", "pending"]
            assert [item["speed_kmh"] for item in snapshots] == [None, 72, None]
            assert all(item["key"] == "T7" and item["raw"] == 20 for item in snapshots)
            assert all(item["schema"] == "example.reading" and item["field_id"] == 2
                       and item["schema_version"] == item["rule_version"] == 1
                       and item["byte_start"] < item["byte_end"] for item in snapshots)
            assert [item["recalculated"] for item in snapshots] == [0, 1, 1]
        overflow = work / "overflow.csv"
        overflow.write_text("sensor,raw\nT7,9223372036854775807\n", encoding="utf-8")
        reported = subprocess.run([program, "explain", "csv", overflow], check=True,
                                  capture_output=True, timeout=20)
        invalid = json.loads(reported.stdout.splitlines()[1])
        assert invalid["status"] == "invalid" and invalid["reason"] == "CalculationFailed"
        assert invalid["error_code"] == -34 and invalid["speed_kmh"] is None

        output.write_bytes(b"previous complete output")
        invalid = work / "invalid.jsonl"
        invalid.write_text('{"sensor":"T7","raw":70000}\n', encoding="utf-8")
        result = convert(program, "jsonl", "binary", invalid, output, check=False)
        assert result.returncode and b"Unrepresentable row 1 field raw expected 0..65535 actual 70000" in result.stderr
        assert output.read_bytes() == b"previous complete output"

        partial = work / "partial.xml"
        partial.write_bytes((work / "xml").read_bytes().split(b"</readings>")[0])
        result = convert(program, "xml", "jsonl", partial, output, check=False)
        assert result.returncode and b"Truncated" in result.stderr
        assert output.read_bytes() == b"previous complete output"
    print("DataFrame: five memory outputs, 20 conversions, independent XML, normalization and atomic rejection passed")


if __name__ == "__main__":
    main()

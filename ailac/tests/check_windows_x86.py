"""Compare native Windows x86-64 programs with the pinned compiler under a runner."""

import argparse
import csv
import json
import shutil
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

from check_core import (
    ROOT, build_lowered_verifier, check_borrowed_slice_sources, check_command_children_sources, check_command_transfers,
    check_compact_call_frames, check_conditional_updates, check_counter_ranges, check_dead_slots, check_full_raw_sums,
    check_directory_entry_sources, check_file_sources, check_float_sources, check_native_command_pipe,
    check_immediate_operands, check_inverted_comparisons, check_loop_offsets, check_native_file_streams, check_owned_resource_diagnostics, check_record_inline, check_record_loop, check_reissued_buffer,
    check_checked_scalar_tasks, check_compact_calls, check_inheritance_sources, check_shared_cell_runtime, check_signed_power_division,
    check_source_queues, check_task_values, check_state_capture, check_state_commit, check_record_scope, check_state_snapshots, check_state_transitions, check_replay_reports, check_property_capture, check_trace_inputs, check_trace_migrations, check_trace_outputs,
    check_raw_arenas, check_sequential_sums, check_raw_file_runtime, check_raw_memory_copy, check_raw_process_runtime, check_raw_stream_calls,
    check_socket_sources,
    expect, flow_fixture, run,
)
from native_scalar_cases import SCALAR_CASES
from native_sdk import check_self_host, compile_package
from reference import copy_reference_seed


WINDOWS = "x86_64-pc-windows-msvc"


def check_pe(image):
    data = image.read_bytes()
    assert data[:2] == b"MZ", image
    offset, = struct.unpack_from("<I", data, 60)
    assert data[offset:offset + 4] == b"PE\0\0", image
    assert struct.unpack_from("<HH", data, offset + 4) == (0x8664, 3), image
    size, = struct.unpack_from("<H", data, offset + 20)
    optional = offset + 24
    assert struct.unpack_from("<H", data, optional) == (0x20B,), image
    assert struct.unpack_from("<H", data, optional + 68) == (3,), image
    entry, = struct.unpack_from("<I", data, optional + 16)
    alignment, file_alignment = struct.unpack_from("<II", data, optional + 32)
    assert (alignment, file_alignment) == (4096, 512), image
    import_rva, import_size = struct.unpack_from("<II", data, optional + 112 + 8)
    iat_rva, iat_size = struct.unpack_from("<II", data, optional + 112 + 12 * 8)
    section = optional + size
    sections = {}
    for expected in (b".text", b".idata", b".bss"):
        name = data[section:section + 8].rstrip(b"\0")
        assert name == expected, image
        virtual, rva, length, start = struct.unpack_from("<IIII", data, section + 8)
        flags, = struct.unpack_from("<I", data, section + 36)
        assert rva % alignment == 0 and length % file_alignment == start % file_alignment == 0, image
        assert start + length <= len(data), image
        sections[name] = (virtual, rva, length, start, flags)
        section += 40
    text_size, text_rva, _, _, flags = sections[b".text"]
    assert text_rva <= entry < text_rva + text_size and flags == 0x60000020, image
    state_size, _, raw_size, file_offset, flags = sections[b".bss"]
    assert state_size >= 8 * 2**20 and raw_size == file_offset == 0 and flags == 0xC0000080, image
    virtual, rva, _, start, flags = sections[b".idata"]
    assert rva <= import_rva < import_rva + import_size <= rva + virtual and flags == 0xC0000040, image
    assert rva <= iat_rva < iat_rva + iat_size <= rva + virtual, image

    def c_string(pointer):
        assert rva <= pointer < rva + virtual, image
        begin = start + pointer - rva
        return data[begin:data.index(0, begin, start + virtual)]

    begin = start + import_rva - rva
    actual = {}
    for descriptor in range(begin, begin + import_size, 20):
        lookup, timestamp, chain, name, table = struct.unpack_from("<5I", data, descriptor)
        if not lookup:
            assert timestamp == chain == name == table == 0 and descriptor == begin + import_size - 20, image
            break
        assert timestamp == chain == 0 and iat_rva <= table < iat_rva + iat_size, image
        imports = []
        while True:
            thunk, = struct.unpack_from("<Q", data, start + lookup - rva)
            counterpart, = struct.unpack_from("<Q", data, start + table - rva)
            assert thunk == counterpart, image
            if not thunk:
                break
            imports.append(c_string(thunk + 2))
            lookup += 8
            table += 8
        actual[c_string(name)] = imports
    assert b"ReadFile" in actual[b"KERNEL32.dll"] and b"WriteFile" in actual[b"KERNEL32.dll"], image
    assert actual[b"SHELL32.dll"] == [b"CommandLineToArgvW"], image
    return data


def check_wire(work, compiler, runner, catalog):
    fixture = work / "wire.alc"
    binary = work / "wire.exe"
    fixture.write_bytes(flow_fixture(catalog,
        ("lit", 63, 65), ("apply", 5), ("write", 63), ("write", 0), "halt",
        ("lit", 63, 70), ("lit", 0, 66), "ret"))
    expect(run(compiler, "core", "link", fixture, binary, "--target", WINDOWS), 0)
    previous = check_pe(binary)
    expect(run(compiler, "core", "link", fixture, "-", "--target", WINDOWS), 0, stdout=previous)
    expect(run(runner, binary), 0, stdout=b"AB")
    fixture.write_bytes(flow_fixture(catalog, ("spawn", 4), ("join", 0, 0), ("write", 0), "halt",
                                     ("lit", 0, 65), "ret"))
    expect(run(compiler, "core", "link", fixture, binary, "--target", WINDOWS), 0)
    expect(run(runner, binary), 0, stdout=b"A")
    previous = check_pe(binary)
    fixture.write_bytes(flow_fixture(catalog, ("spawn", 1, 1, 1), "halt"))
    expect(run(compiler, "core", "link", fixture, binary, "--target", WINDOWS), 2,
           b"AILCORE input instruction 0: invalid operands for serialized instruction")
    assert check_pe(binary) == previous


def check_values(work, compiler, runner, flags):
    package = work / "values"
    units = package / "src"
    units.mkdir(parents=True)
    manifest = package / "aila.toml"
    manifest.write_text('[package]\nname = "windows-values"\nversion = "1"\nmode = "safe"\n')
    (units / "data.aila").write_text('export function entryKey() -> Bytes { return Bytes("x"); }\n')
    source = units / "main.aila"
    binary = work / "values.exe"
    source.write_text(r'''
import { entryKey } from "./data.aila";
import { appendBytes, bufferByteAt, freeze } from "std/bytes";
import { utf8ErrorOffset } from "std/string";

record Item { number: i64; label: Bytes; }
const key = entryKey();
const items = new HashMap<Bytes, Item>(4096);
const values = new List<Item>(4096);
let number = 0;
while (number < 3072) {
    (use values).append(Item { number: number, label: key });
    number = number + 1;
}
const old = values.slice(1, 2000);
const first = old.at(0);
const last = old.at(1998);
if (first.number !== 1 || last.number !== 1999 || last.label !== key) { fail(); }
(use items).put(key, last);
const result = items.get(key);
match result {
    Some(item) { if (item.number !== 1999) { fail(); } }
    None { fail(); }
}
const buffer = Buffer.bytes(8);
appendBytes(use buffer, Bytes("a🚀"));
if (bufferByteAt(use buffer, 1) !== 240) { fail(); }
const frozen = freeze(give buffer);
if (frozen !== Bytes("a🚀") || utf8ErrorOffset(frozen) !== -1) { fail(); }
write("records, bytes and collections");
''')
    expect(run(compiler, "--package", "--manifest-path", manifest, "-o", binary, "--target", WINDOWS, *flags), 0)
    check_pe(binary)
    expect(run(runner, binary), 0, stdout=b"records, bytes and collections")


def check_streams(work, compiler, runner, flags):
    source = work / "streams.aila"
    binary = work / "streams.exe"
    first = work / "первый вход"
    output = work / "一 результат"
    first.write_bytes(b"AB")
    output.write_bytes(b"previous")
    source.write_text(r'''
if (argument(1, 1000) < 1 || argument(2, 6000) < 1 || argument(3, 11000) < 1) { fail(); }
if (read() !== 83) { fail(); }
inputFrom(1000);
if (read() !== 65) { fail(); }
try { inputFrom(11000); fail(); } catch (reason) { if (reason !== -1013) { throw reason; } }
if (read() !== 66 || read() !== -1) { fail(); }
let attempt = 0;
while (attempt < 40) {
    inputFrom(1000);
    if (read() !== 65) { fail(); }
    attempt = attempt + 1;
}
outputTo(6000);
// The UTF-8 conversion of the candidate fails and preserves the earlier path.
memory[16000] = 255;
try { outputTo(16000); fail(); } catch (reason) { if (reason !== -1012) { throw reason; } }
memory[6000] = 0;
write(255);
write(read());
if (argument(4, 16000) !== -1) { fail(); }
''')
    expect(run(compiler, source, "-o", binary, "--target", WINDOWS, *flags), 0)
    paths = (first.name, output.name, "missing")
    expect(run(runner, binary, *paths, "reject", cwd=work, input=b"S"), 2, b"program rejected its input (fail)")
    assert output.read_bytes() == b"previous"
    expect(run(runner, binary, *paths, cwd=work, input=b"S"), 0)
    assert first.read_bytes() == b"AB" and output.read_bytes() == b"\xffB"

    source.write_text('argument(1, 1000); outputTo(1000);\n')
    expect(run(compiler, source, "-o", binary, "--target", WINDOWS, *flags), 0)
    expect(run(runner, binary, output.name, cwd=work), 0)
    assert output.read_bytes() == b""


def check_host_paths(profile, work, compiler, runner, flags):
    directory = work / "path scope"
    directory.mkdir()
    marker = "путь 🚀"
    (directory / marker).write_bytes(b"marker")
    link = run(runner, "cmd", "/d", "/c", "mklink", "alias", marker, cwd=directory)
    assert link.returncode == 0, link
    source = directory / "paths.aila"
    source.write_text(r'''
import { byteAt, byteLength, openReadFollowing } from "std/bytes";
import { currentExecutablePath } from "std/command";
import { loadedExecutablePath, resolvedHostPath } from "std/os/windows/filesystem-path";
import { Path } from "std/path";

const expected = resolvedHostPath(Bytes("путь 🚀"));
if (expected !== resolvedHostPath(Bytes("alias")) ||
    expected !== resolvedHostPath(Bytes("../path scope/путь 🚀")) ||
    byteAt(expected, 0) !== 47 || byteAt(expected, 2) !== 58) { throw -201; }
const handle = openReadFollowing(expected);
const executable = currentExecutablePath();
if (loadedExecutablePath() !== executable || byteLength(executable) < 4) { throw -202; }

const local = new Path(Bytes("/C:/file"));
const drive: Path = local.parent();
const shared = new Path(Bytes("//server/share/file"));
const share: Path = shared.parent();
const parent: Path = share.parent();
if (!drive.root() || drive.bytes() !== Bytes("/C:/") ||
    !share.root() || share.bytes() !== Bytes("//server/share/") || parent.bytes() !== share.bytes()) { throw -207; }

const input = 100;
const output = 200;
copyBytes(input, ".\0");
memory[output] = 123;
if (linuxIo(102, input, output, 1) !== -36 || memory[output] !== 123) { throw -203; }
if (linuxIo(102, -1, output, 4096) !== -22 || linuxIo(41, -1, 100, 0) !== -22) { throw -204; }
if (linuxIo(789, 0, 0, 0) !== -38) { throw -205; }
memory[300] = input;
memory[301] = output;
memory[302] = 4096;
const size = linuxIo(102, 300);
if (size <= 1 || memory[output + size - 1] !== 0 || linuxIo(41, output, 4096, 0) <= 1) { throw -206; }
memory[output] = 123;
copyBytes(input, "путь 🚀\0");
if (linuxIo(40, input, output, 4096) !== -22) { throw -208; }
copyBytes(input, "alias\0");
if (linuxIo(40, input, output, 4096) !== -95) { throw -209; }
copyBytes(input, "missing\0");
if (linuxIo(40, input, output, 4096) !== -2 || memory[output] !== 123) { throw -210; }
write(65);
''', encoding="utf-8")
    image = directory / "paths.exe"
    expect(run(compiler, source, "-o", image, "--target", WINDOWS, *flags), 0)
    expect(run(runner, image, cwd=directory), 0, stdout=b"A")
    print(f"{profile}: canonical Windows paths, drive and share roots, module path and raw call windows PASS",
          flush=True)


def check_builder_scaffold(profile, work, compiler, runner, flags):
    tools = ROOT.parent / "tools"
    installed = work / "ailac.exe"
    shutil.copy2(compiler, installed)
    builder = work / "aila-build.exe"
    compile_package((runner, installed), tools / "build/aila.toml", builder, WINDOWS, flags, work)
    check_pe(builder)
    cli = work / "aila.exe"
    compile_package((runner, installed), tools / "cli/aila.toml", cli, WINDOWS, flags, work)
    check_pe(cli)
    invocation = (runner, cli)
    expect(run(*invocation, "new", "scaffold", cwd=work), 0)
    expect(run(*invocation, "new", "library", "--lib", cwd=work), 0)
    expect(run(*invocation, "new", "scaffold", cwd=work), 2, b"create project directory failed, errno 17")
    source = work / "library/src/lib.aila"
    assert source.read_bytes() == b"export function answer() { return 42; }\n"
    project = work / "scaffold"
    application = project / "aila.toml"
    assert application.read_bytes() == b'[package]\nname = "scaffold"\nversion = "0.1.0"\n'
    planned = run(*invocation, "plan", *flags, cwd=project)
    assert planned.returncode == 0 and not planned.stderr, planned
    plan = json.loads(planned.stdout)
    assert plan["host"] == plan["target"] == WINDOWS and plan["profile"] == profile, plan
    assert [step["kind"] for step in plan["steps"]] == ["compile", "publish"], plan
    target = project / "target"
    assert not target.exists()
    expect(run(*invocation, "check", *flags, cwd=project), 0)
    built = run(*invocation, "build", *flags, cwd=project)
    assert built.returncode == 0 and not built.stdout and built.stderr.startswith(b"rebuild: "), built
    check_pe(target / profile / "scaffold.exe")
    expect(run(*invocation, "run", *flags, cwd=project), 0, stdout=b"Hello, Aila!\n")
    tests = project / "tests"
    tests.mkdir()
    (tests / "smoke.aila").write_text("if (40 + 2 !== 42) { fail(); }\n")
    tested = run(*invocation, "test", *flags, cwd=project)
    expect(tested, 0, b"PASS smoke.aila")
    assert tested.stderr.splitlines()[-1] == b"1 passed, 0 failed", tested
    print(f"{profile}: self-hosted Windows SDK creates, plans, checks, builds, runs and tests a package PASS",
          flush=True)


def check_tasks(profile, work, compiler, runner, flags):
    target = ("--target", WINDOWS)
    image = work / "native-threads.exe"
    seed = work / "seed"
    for tool, target_args, prefix in ((seed, (), ()), (compiler, target, (runner,))):
        source = ROOT.parent / "tests/native/threads.aila"
        expect(run(tool, *target_args, *flags, source, "-o", image), 0)
        (work / "task A").write_bytes(b"A")
        (work / "task B").write_bytes(b"B")
        expect(run(*prefix, image, "task A", "task B", cwd=work), 0,
               stdout=b"B" * 5000 + b"\n" + b"A" * 5000 + b"\nthreads ok\n")

    source = work / "task-exit.aila"
    for tool, target_args, prefix in ((seed, (), ()), (compiler, target, (runner,))):
        source.write_text("function worker() { return 65; } spawn worker();")
        expect(run(tool, *target_args, *flags, source, "-o", image), 0)
        expect(run(*prefix, image), 2, b"main exited with unjoined tasks")
        source.write_text(r"""
function worker() {
    copyBytes(1000, "worker-output.txt\0");
    try { outputTo(1000); fail(); }
    catch (reason) { return reason; }
}
if (join(spawn worker()) !== -1014) { fail(); }
write(65);
""")
        expect(run(tool, *target_args, *flags, source, "-o", image), 0)
        expect(run(*prefix, image, cwd=work), 0, stdout=b"A")
        assert not (work / "worker-output.txt").exists()
    check_checked_scalar_tasks(profile, work, compiler, flags, target=target, runner=(runner,))
    check_task_values(profile, work, compiler, flags, target=target, runner=(runner,))

    source = work / "task-descriptors.aila"
    shutil.copyfile(ROOT / "tests/fixtures/task_descriptors.aila", source)
    imports, body = source.read_text().split("\n\n", 1)
    source.write_text(imports + """

function createBoundSocket() -> Socket {
    const listener = tcp4();
    if (bindIpv4(use listener, 2130706433, 0) !== 0) { fail(); }
    return give listener;
}

match spawn createBoundSocket() {
    Started(task) {
        const accepted = join(give task);
        if (localPort(use accepted) <= 0 || closeSocket(give accepted) !== 0) { fail(); }
    }
    NotStarted(reason) { throw reason; }
}

""" + body)
    manifest = work / "task-descriptors.toml"
    manifest.write_text('[package]\nname = "task-descriptors"\nversion = "0.1.0"\nmode = "safe"\n'
                        'trusted-adapters = ["std/bytes", "std/socket"]\n')
    (work / "fixture").write_bytes(b"task data")
    for tool, target_args, prefix in ((seed, (), ()), (compiler, target, (runner,))):
        emitted = run(tool, *target_args, *flags, "--manifest-path", manifest, source, "-o", image)
        assert emitted.returncode == 0 and not emitted.stdout, emitted
        notes = b"Trusted adapter: std/bytes\nTrusted adapter: std/socket\n"
        assert emitted.stderr == notes, emitted
        outcome = run(*prefix, image, cwd=work, input=b"+++")
        assert (outcome.returncode, outcome.stdout, outcome.stderr) == (
            0, b"file socket\n", b"before group\nmembers live\nafter group\n",
        ), outcome
    print(f"{profile}: Win32 threads, task ownership, redirected input and ordered join PASS", flush=True)


def check(compiler, runner, profile, *, self_host=False):
    flags = ("--release",) if profile == "release" else ()
    target = ("--target", WINDOWS)
    with TemporaryDirectory(prefix="ailac-windows-x86-") as directory:
        work = Path(directory)
        seed = copy_reference_seed(work)
        source = work / "scalar.aila"
        binary = work / "windows.exe"
        reference = work / "reference"
        for name, body, args, data, status, stdout, stderr in SCALAR_CASES:
            source.write_text(body)
            expect(run(compiler, source, "-o", binary, *target, *flags), 0)
            check_pe(binary)
            expect(run(seed, *flags, source, "-o", reference), 0)
            for command in ((runner, binary), (reference,)):
                outcome = run(*command, *args, input=data)
                assert (outcome.returncode, outcome.stdout, outcome.stderr) == (status, stdout, stderr), (name, outcome)
        print(f"{profile}: {len(SCALAR_CASES)} scalar and console programs PASS", flush=True)
        with (ROOT / "spec/core.tsv").open(newline="") as spec:
            catalog = list(csv.DictReader(spec, delimiter="\t"))
        check_wire(work, compiler, runner, catalog)
        check_tasks(profile, work, compiler, runner, flags)
        opcodes = {row["name"]: int(row["opcode"]) for row in catalog}
        verifier = build_lowered_verifier(work, flags, compiler=compiler)
        check_immediate_operands(work, verifier, opcodes, target=WINDOWS, runner=(runner,))
        check_shared_cell_runtime(profile, work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_state_capture(profile, work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_state_commit(profile, work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_record_scope(profile, work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_reissued_buffer(work, verifier, opcodes, target=WINDOWS, runner=(runner,))
        check_source_queues(profile, work, compiler, flags, target=target, runner=(runner,))
        check_state_snapshots(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_state_transitions(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_inheritance_sources(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_borrowed_slice_sources(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_trace_outputs(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_trace_inputs(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_trace_migrations(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_replay_reports(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_property_capture(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        print(f"{profile}: PE headers, imports, AILCORE publication and rejection PASS", flush=True)
        check_values(work, compiler, runner, flags)
        print(f"{profile}: record arena growth, bytes, buffers, collections and UTF-8 PASS", flush=True)
        check_raw_arenas(profile, work, compiler, flags, target=target, runner=(runner,),
                         suffix=".exe", address_space_limit=False)
        check_streams(work, compiler, runner, flags)
        print(f"{profile}: Unicode stream paths, replacement, binary data and preserved output PASS", flush=True)
        check_float_sources(profile, work, compiler, flags, target=target, runner=(runner,))
        if profile == "release":
            check_compact_calls(work, compiler, target=target, runner=(runner,), suffix=".exe")
            check_signed_power_division(work, compiler, target=target, runner=(runner,), suffix=".exe")
        # A Unix symlink on Wine's Z: drive is exposed as an ordinary file.
        # Have Win32 create a reparse point so both open policies are tested.
        def native_link(directory):
            result = run(runner, "cmd", "/d", "/c", "mklink", "link", "input", cwd=directory)
            assert result.returncode == 0, result

        check_file_sources(profile, work, compiler, flags, target=target, runner=(runner,),
                           descriptor_limit=False, suffix=".exe", native_link=native_link)
        def native_directory_link(directory):
            result = run(runner, "cmd", "/d", "/c", "mklink", "/d", "link", "child", cwd=directory)
            assert result.returncode == 0, result

        check_directory_entry_sources(profile, work, compiler, flags, target=target, runner=(runner,),
                                      suffix=".exe", native_link=native_directory_link)
        check_socket_sources(profile, work, compiler, flags, target=target, runner=(runner,),
                             descriptor_limit=False, suffix=".exe")
        check_command_transfers(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_command_children_sources(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_inverted_comparisons(work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_conditional_updates(work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_loop_offsets(work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_counter_ranges(work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_full_raw_sums(work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        if profile == "release":
            check_compact_call_frames(work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
            check_dead_slots(work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
            check_record_inline(work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
            check_record_loop(work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_native_file_streams(profile, work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_native_command_pipe(profile, work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_owned_resource_diagnostics(profile, work, verifier, opcodes, target=WINDOWS, runner=(runner,), suffix=".exe")
        check_host_paths(profile, work, compiler, runner, flags)
        check_raw_file_runtime(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_raw_memory_copy(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_sequential_sums(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        check_raw_stream_calls(work, compiler, target=target, runner=(runner,), suffix=".exe")
        check_raw_process_runtime(profile, work, compiler, flags, target=target, runner=(runner,), suffix=".exe")
        if self_host:
            host = work / "self-host"
            sdk = ROOT.parent / "stdlib"
            shutil.copytree(sdk / "src", host / "stdlib" / "src")
            shutil.copy2(sdk / "aila.toml", host / "stdlib")
            native = check_self_host(profile, host, compiler, runner, flags, WINDOWS, check_pe, executable_suffix=".exe")
            check_builder_scaffold(profile, host, native, runner, flags)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("runner", type=Path)
    parser.add_argument("--profile", choices=("debug", "release"), default="debug")
    parser.add_argument("--self-host", action="store_true", help="also verify three matching Windows compiler images")
    args = parser.parse_args()
    check(args.compiler.resolve(), args.runner.resolve(), args.profile, self_host=args.self_host)

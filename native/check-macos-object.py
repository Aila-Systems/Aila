"""Check Mach-O layout and exercise the same arm64 text via a POSIX ABI fixture."""

import argparse
import csv
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from linux_files import check_linux_files, check_linux_ownership
from linux_process import check_linux_process

project = Path(__file__).resolve().parent.parent
target = "aarch64-apple-darwin"
runtime = project / "stdlib/native/darwin-arm64.c"


def invoke(*command, status=0, cwd=None, stdin=None, env=None, timeout=100):
    result = subprocess.run(command, capture_output=True, timeout=timeout, cwd=cwd, input=stdin, env=env)
    assert result.returncode == status, (command, result)
    return result


def text_and_relocation(image):
    data = image.read_bytes()
    magic, cpu, subtype, file_type, commands, command_bytes, _, _ = struct.unpack_from("<8I", data)
    assert (magic, cpu, subtype, file_type) == (0xFEEDFACF, 0x0100000C, 0, 1)
    position = 32
    for _ in range(commands):
        kind, size = struct.unpack_from("<II", data, position)
        if kind == 0x19:
            section = position + 72
            assert data[section:section + 6] == b"__text"
            length, start, alignment, table, count = struct.unpack_from("<Q4I", data, section + 40)
            assert alignment in (2, 12) and count == 1
            address, relocation = struct.unpack_from("<2I", data, table)
            assert relocation == 0x2D000001 and address + 4 < length
            assert struct.unpack_from("<I", data, start + address) == (0x94000000,)
            assert start >= 32 + command_bytes and start % (1 << alignment) == 0
            assert table == start + length
            return data[start:table], address, alignment
        position += size
    raise AssertionError("Mach-O is missing its text segment")


def linux_link(options, work, image, text, branch, alignment, ffi=False):
    raw = work / "instructions.bin"
    raw.write_bytes(text)
    name = json.dumps(str(raw), ensure_ascii=False)
    assembly = work / "entry.S"
    assembly.write_text(
        f".text\n.p2align {alignment}\n.globl aila_darwin_start\n"
        ".type aila_darwin_start,%function\naila_darwin_start:\n"
        f".incbin {name}, 0, {branch}\nbl aila_darwin_syscall\n"
        f'.incbin {name}, {branch + 4}\n.section .note.GNU-stack,"",%progbits\n'
    )
    flags = ("-DAILA_DARWIN_FFI",) if ffi else ()
    libraries = ("-ldl",) if ffi else ()
    invoke(options.linux_cc, "-std=c11", "-O2", "-pthread", "-Wall", "-Wextra", "-Werror", *flags,
           runtime, runtime.with_name("darwin-sockets.c"), runtime.with_name("darwin-tasks.c"), assembly,
           *libraries, "-o", image)


def check_executable(image):
    data = image.read_bytes()
    magic, cpu, _, file_type, commands = struct.unpack_from("<5I", data)
    assert (magic, cpu, file_type) == (0xFEEDFACF, 0x0100000C, 2)
    position = 32
    kinds = set()
    for _ in range(commands):
        kind, size = struct.unpack_from("<II", data, position)
        kinds.add(kind)
        position += size
    assert {0xE, 0x1D, 0x80000028}.issubset(kinds)  # DYLINKER, CODE_SIGNATURE, MAIN
    assert b"/usr/lib/libSystem.B.dylib\0" in data


def check_dylib(image):
    assert struct.unpack_from("<4I", image.read_bytes()) == (0xFEEDFACF, 0x0100000C, 0, 6), image


def check_native_driver(options, compiler, work, hello):
    sdk = work / "SDK для macOS"
    sdk.mkdir()
    (sdk / "stdlib").symlink_to(project / "stdlib", target_is_directory=True)
    driver = sdk / "ailac"
    obj = sdk / "driver.o"
    invoke(compiler, "--emit-object", "--target", target, "--package",
           "--manifest-path", project / "compiler/aila.toml", "-o", obj)
    linux_link(options, work, driver, *text_and_relocation(obj))
    environment = dict(os.environ, DARWIN_ZIG=str(Path(options.zig).resolve()), QEMU_LD_PREFIX=options.sysroot)
    environment["ZIG_GLOBAL_CACHE_DIR"] = str(work / "zig-cache")

    def native(*arguments, status=0, stdin=None):
        return invoke("sh", project / "native/with-linux-emulation.sh", "aarch64", options.qemu,
                      driver, *arguments, status=status, stdin=stdin, env=environment)

    output = work / "привет Mac"
    native(hello, "-o", output)
    check_executable(output)
    original = output.read_bytes()
    broken = work / "broken.aila"
    broken.write_text("missingFunction();\n")
    rejected = native(broken, "-o", output, status=2)
    assert b"unknown function" in rejected.stderr and output.read_bytes() == original
    output.write_bytes(native(hello, "--target", target, "-o", "-").stdout)
    check_executable(output)
    output.write_bytes(native(stdin=hello.read_bytes()).stdout)
    check_executable(output)
    print("The Darwin compiler driver preserved prior output and linked both named and streamed artifacts.")
    unconfigured = dict(environment)
    unconfigured.pop("DARWIN_ZIG", None)
    unconfigured.pop("SDKROOT", None)
    probe = (compiler, "--require-target", "backend", "--target", target)
    assert b"TARGET002" in invoke(*probe, status=2, env=unconfigured).stderr
    assert invoke(*probe, env=environment).stdout == target.encode() + b"\0"
    invoke(compiler, hello, "--target", target, "-o", output, env=environment)
    check_executable(output)
    print("The Linux compiler selected the configured Darwin toolchain and linked Mach-O.")
    return sdk, environment


def check_macos_ffi(options, compiler, work, sdk, environment):
    environment = dict(environment, AILA_DARWIN_LIBFFI=options.ffi_sysroot,
                       AILA_AARCH64_SYSROOT=options.sysroot, QEMU_LD_PREFIX=options.sysroot,
                       AARCH64_CC=options.linux_cc, AARCH64_CXX=options.linux_cxx)
    compile_ffi = project / "stdlib/native/build-ffi.sh"
    bridge_source = project / "stdlib/native/ffi.c"
    shared_test = project / "tests/native/ffi_fixture.cpp"
    raw = work / "c и cpp"
    raw.mkdir()
    bridge = raw / "libaila-ffi.dylib"
    library = raw / "libfixture.dylib"
    posix = raw / "posix"
    posix.mkdir()
    linux_bridge = posix / bridge.name
    linux_library = posix / library.name
    for target_flag, target_bridge, target_library in (
        ("--macos", bridge, library), ("--aarch64", linux_bridge, linux_library)
    ):
        invoke("sh", compile_ffi, target_flag, bridge_source, target_bridge, env=environment)
        invoke("sh", compile_ffi, target_flag, shared_test, target_library, "cpp", env=environment)
    for dylib in (bridge, library):
        check_dylib(dylib)
    missing_bridge = raw / "missing bridge"
    missing_bridge.mkdir()
    missing_source = raw / "missing-bridge.aila"
    missing_source.write_text('import { ffiOpen } from "std/ffi";\n'
                              'copyBytes(0, "libfixture.dylib\\0");\n'
                              'if (ffiOpen(0) !== -2) { fail(); }\n'
                              'write("missing bridge\\n");\n')

    def object_file(source, *flags):
        obj = raw / "ffi.o"
        invoke(compiler, "--emit-object", "--target", target, "--ffi", source, "-o", obj, *flags)
        return obj

    def run_ffi(obj, folder, *arguments):
        image = folder / "posix-program"
        linux_link(options, work, image, *text_and_relocation(obj), ffi=True)
        result = invoke(options.qemu, "-L", options.sysroot, image, *arguments)
        assert not result.stderr, result
        return result.stdout

    for profile in ((), ("--release",)):
        obj = object_file(project / "tests/native/ffi.aila", *profile)
        macho = raw / "macho-program"
        invoke("sh", project / "native/link-macos.sh", obj, macho, "--ffi", env=environment)
        check_executable(macho)
        expected = bytes(65 + index % 26 for index in range(22000)) + b"C++ finalizer\n"
        assert run_ffi(obj, posix, linux_library, "libc.so.6") == expected
        assert run_ffi(object_file(missing_source, *profile), missing_bridge) == b"missing bridge\n"

    app = work / "пакет FFI"
    shutil.copytree(project / "native/fixtures/macos-ffi-sdk", app)
    manifest = app / "aila.toml"
    native_dir = app / "код C"
    source = app / "src/main.aila"
    invoke("sh", compile_ffi, "--aarch64", native_dir / "верх.c", posix / "libupper.dylib", "c", env=environment)
    invoke("sh", compile_ffi, "--aarch64", native_dir / "конец.cpp", posix / "libsuffix.dylib", "cpp", env=environment)
    for profile in ((), ("--release",)):
        obj = object_file(source, "--manifest-path", manifest, *profile)
        assert run_ffi(obj, posix) == b"adapter passed\n"

    builder_obj = sdk / "builder.o"
    invoke(compiler, "--emit-object", "--target", target, "--package",
           "--manifest-path", project / "tools/build/aila.toml", "-o", builder_obj)
    builder = sdk / "aila-build"
    linux_link(options, work, builder, *text_and_relocation(builder_obj))

    def build(*flags, status=0):
        return invoke("sh", project / "native/with-linux-emulation.sh", "aarch64", options.qemu,
                      builder, sdk / "ailac", "build", "--manifest-path", manifest, "--release",
                      *flags, status=status, env=environment)

    build()
    entry = app / "target/release/darwin-ffi"
    published = entry.resolve()
    for name in (bridge.name, "libupper.dylib", "libsuffix.dylib"):
        check_dylib(published.parent / name)
    check_executable(published)
    build()
    assert entry.resolve() == published
    (app / "libupper.dylib").write_bytes((posix / "libupper.dylib").read_bytes())
    manifest.write_text(manifest.read_text().replace(
        'upper = { source = "код C/верх.c", library = "libupper.dylib" }', 'upper = "libupper.dylib"'
    ))
    rejected = build("--diagnostics=json", status=2)
    assert b'"code":"TARGET006"' in rejected.stderr and entry.resolve() == published, rejected
    print("Darwin C/C++ and checked FFI calls passed via the POSIX fixture. Mach-O publication rejected an ELF dylib.")


def check_rewrite_driver(options, compiler, work, environment):
    sdk = work / "SDK для Darwin"
    sdk.mkdir()
    (sdk / "stdlib").symlink_to(project / "stdlib", target_is_directory=True)
    driver = sdk / "ailac"
    obj = work / "driver.o"
    invoke(compiler, "--emit-object", "--target", target, "--package",
           "--manifest-path", project / "ailac/aila.toml", "-o", obj)
    linux_link(options, work, driver, *text_and_relocation(obj))
    alias = work / "SDK alias"
    alias.mkdir()
    (alias / "ailac").symlink_to(driver)
    command = (options.qemu, "-L", options.sysroot, alias / "ailac")

    package = work / "пакет с пробелами"
    sources = package / "src"
    sources.mkdir(parents=True)
    manifest = package / "aila.toml"
    manifest.write_text('[package]\nname = "darwin-host-probe"\nversion = "1"\nmode = "safe"\n')
    (sources / "value.aila").write_text('export function banner() -> Bytes { return Bytes("Aila эхо"); }\n')
    main = sources / "main.aila"
    main.write_text('import { utf8ErrorOffset } from "std/string";\n'
                    'import { banner } from "./relative.aila";\n'
                    'if (utf8ErrorOffset(banner()) !== -1) { fail(); }\nwrite("Darwin host\\n");\n')
    (sources / "relative.aila").symlink_to("value.aila")
    package_alias = work / "project alias"
    package_alias.symlink_to(package, target_is_directory=True)
    selected = ("--package", "--manifest-path", package_alias / manifest.name)
    dependencies = invoke(*command, "--dependencies", *selected, cwd="/", env=environment).stdout.split(b"\0")
    assert os.fsencode(sources / "value.aila") in dependencies, dependencies
    assert os.fsencode(project / "stdlib/src/string.aila") in dependencies, dependencies

    linux_image = work / "host-package"
    invoke(*command, *selected, "--target", "x86_64-unknown-linux-gnu", "-o", linux_image, cwd="/", env=environment)
    assert invoke(linux_image).stdout == b"Darwin host\n"
    mach_image = work / "linked-from-darwin"
    invoke(*command, *selected, "-o", mach_image, cwd="/", env=environment)
    check_executable(mach_image)

    outside = work / "external.aila"
    outside.write_bytes((sources / "value.aila").read_bytes())
    relative = sources / "relative.aila"
    relative.unlink()
    relative.symlink_to(outside)
    previous = linux_image.read_bytes()
    rejected = invoke(*command, *selected, "--target", "x86_64-unknown-linux-gnu", "-o", linux_image,
                      "--diagnostics=json", status=2, cwd="/", env=environment)
    assert "package" in json.loads(rejected.stderr)["message"], rejected
    assert linux_image.read_bytes() == previous
    print("ailac Darwin host paths, symlinked SDK and independent native cross-builds passed via the POSIX fixture.")
    if options.ffi_sysroot:
        check_macos_ffi(options, compiler, work, sdk, environment)
    if options.self_host:
        check_rewrite_self_host(options, work, sdk, command, environment)


def check_rewrite_self_host(options, work, sdk, command, environment):
    from hashlib import sha256

    rebuilt_obj = work / "rebuilt.o"
    repeated_obj = work / "repeated.o"
    rebuilt_driver = sdk / "rebuilt-ailac"
    rebuild = ("--target", target, "--emit-object", "--release", "--package",
               "--manifest-path", project / "ailac/aila.toml")
    invoke(*command, *rebuild, "-o", rebuilt_obj, cwd="/", env=environment, timeout=900)
    linux_link(options, work, rebuilt_driver, *text_and_relocation(rebuilt_obj))
    invoke(options.qemu, "-L", options.sysroot, rebuilt_driver, *rebuild,
           "-o", repeated_obj, cwd="/", env=environment, timeout=900)
    assert rebuilt_obj.read_bytes() == repeated_obj.read_bytes()

    linker = project / "native/link-macos.sh"
    rebuilt = work / "rebuilt-macho"
    repeated = work / "repeated-macho"
    for obj, image in ((rebuilt_obj, rebuilt), (repeated_obj, repeated)):
        invoke("sh", linker, obj, image, env=environment)
        check_executable(image)
    result = repeated.read_bytes()
    assert rebuilt.read_bytes() == result
    print(f"Darwin release self-host via POSIX fixture: stages 2 and 3 match ({len(result)} bytes, SHA-256 {sha256(result).hexdigest()}).")


def check_rewrite(options, compiler, work):
    sys.path.insert(0, str(project / "ailac/tests"))
    from check_core import (
        check_command_sources, check_directory_sources, check_file_sources, check_inheritance_sources, check_raw_process,
        check_socket_sources, check_source_tasks, flow_fixture,
    )
    from native_scalar_cases import SCALAR_CASES

    hello = project / "examples/script/hello.aila"
    source = work / "script.aila"
    obj = work / "program.o"
    output = work / "привет Mac"
    posix = work / "posix-program"
    environment = dict(os.environ, SDKROOT=str(work / "missing-sdk"))
    environment.pop("DARWIN_ZIG", None)
    probe = (compiler, "--target", target, "--require-target")
    assert b"TARGET002" in invoke(*probe, "backend", status=2, env=environment).stderr
    assert b"TARGET006" in invoke(*probe, "ffi", status=2, env=environment).stderr
    assert invoke(*probe, "analysis", env=environment).stdout == target.encode() + b"\0"
    build = (compiler, "--target", target)
    runner = (options.qemu, "-L", options.sysroot)
    for profile in ((), ("--release",)):
        for case, body, args, stdin, status, stdout, stderr in SCALAR_CASES:
            source.write_text(body)
            invoke(*build, "--emit-object", source, "-o", obj, *profile, env=environment)
            text, branch, alignment = text_and_relocation(obj)
            assert alignment == 12, obj
            linux_link(options, work, posix, text, branch, alignment)
            result = invoke(*runner, posix, *args, status=status, stdin=stdin, cwd=work)
            assert (result.stdout, result.stderr) == (stdout, stderr), (case, result)

    for profile in ("debug", "release"):
        files = work / profile
        files.mkdir()
        shutil.copy2(project / "bootstrap/seed/ailac-linux-x86_64", files / "seed")
        (files / "stdlib").symlink_to(project / "stdlib", target_is_directory=True)
        flags = ("--release",) if profile == "release" else ()

        def compile_for_runner(selected, source, output, *arguments):
            options_and_profile = arguments if "--release" in arguments else (*arguments, *flags)
            invoke(selected, "--target", target, "--emit-object", source, "-o", obj, *options_and_profile, env=environment)
            linux_link(options, work, output, *text_and_relocation(obj))

        check_file_sources(profile, files, compiler, flags, runner=runner, fixture_compile=compile_for_runner)
        check_inheritance_sources(profile, files, compiler, flags, target=("--target", target),
                                  runner=runner, fixture_compile=compile_for_runner)
        check_directory_sources(profile, files, compiler, flags, runner=runner, fixture_compile=compile_for_runner)
        raw_work = files / "raw"
        raw_work.mkdir()
        compile_for_runner(compiler, project / "ailac/tests/fixtures/raw_files.aila", posix)
        result = invoke(*runner, posix, cwd=raw_work)
        assert result.stdout == b"raw files ok\n" and not result.stderr
        assert not list(raw_work.iterdir())
        check_raw_process(profile, files, compiler, flags, runner=runner, fixture_compile=compile_for_runner)
        check_command_sources(profile, files, compiler, flags, target=("--target", target),
                              runner=runner, fixture_compile=compile_for_runner)
        check_socket_sources(profile, files, compiler, flags, runner=runner, fixture_compile=compile_for_runner)
        check_source_tasks(profile, files, compiler, flags, target=("--target", target),
                           runner=runner, fixture_compile=compile_for_runner)

    environment["DARWIN_ZIG"] = str(Path(options.zig).resolve())
    for capability in ("backend", "ffi"):
        assert invoke(*probe, capability, env=environment).stdout == target.encode() + b"\0"
    for profile in ((), ("--release",)):
        invoke(*build, hello, "-o", output, *profile, env=environment)
        check_executable(output)
        assert output.stat().st_mode & 0o777 == 0o755
        image = output.read_bytes()
        assert invoke(*build, hello, "-o", "-", *profile, env=environment).stdout == image
        output.write_bytes(invoke(compiler, "source", "compile", hello, "-", "--target", target,
                                  *profile, env=environment).stdout)
        check_executable(output)

    with (project / "ailac/spec/core.tsv").open(newline="") as spec:
        catalog = list(csv.DictReader(spec, delimiter="\t"))
    core = work / "program.alc"
    core.write_bytes(flow_fixture(catalog, ("lit", 0, 65), ("write", 0), "halt"))
    invoke(compiler, "core", "link", core, output, "--target", target, env=environment)
    check_executable(output)
    invoke(*build, "--ffi", project / "tests/native/ffi.aila", "-o", output, env=environment)
    check_executable(output)
    assert b"libaila-ffi.dylib\0" in output.read_bytes()

    fake = work / "broken zig"
    fake.write_text("#!/bin/sh\nprintf 'deliberate linker failure\\n' >&2\nhead -c 65536 /dev/zero >&2\nexit 17\n")
    fake.chmod(0o755)
    original = output.read_bytes()
    rejected = invoke(*build, hello, "-o", output, "--diagnostics=json", status=2,
                      env=dict(environment, DARWIN_ZIG=str(fake)))
    log = json.loads(rejected.stderr)
    assert log["code"] == "CLI003" and "deliberate linker failure" in log["message"], log
    assert rejected.stdout == b"" and output.read_bytes() == original
    print("ailac: Mach-O linking and atomic publication passed; scalar, file, process, socket and task code ran via the POSIX fixture.")
    check_rewrite_driver(options, compiler, work, environment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path(os.environ.get("AILAC", "target/native/ailac")))
    parser.add_argument("--linux-cc", required=True)
    parser.add_argument("--qemu", required=True)
    parser.add_argument("--sysroot", required=True)
    parser.add_argument("--clang", default="clang")
    parser.add_argument("--macho-linker")
    parser.add_argument("--zig", help="also check the native compiler driver with actual Darwin libc")
    parser.add_argument("--rewrite", action="store_true", help="check the compiler from ailac/ and the Darwin runtime")
    parser.add_argument("--self-host", action="store_true", help="also compare stages 2 and 3 through the Darwin POSIX fixture")
    parser.add_argument("--ffi-sysroot", help="also check FFI using an arm64 macOS libffi installation")
    parser.add_argument("--linux-cxx")
    options = parser.parse_args()
    if options.self_host and not options.rewrite:
        parser.error("--self-host requires --rewrite")
    if options.rewrite and not options.zig:
        parser.error("--rewrite requires --zig")
    if not options.rewrite and not options.macho_linker:
        parser.error("the reference compiler check requires --macho-linker")
    if options.ffi_sysroot and (not options.zig or not options.linux_cxx):
        parser.error("--ffi-sysroot requires --zig and --linux-cxx")
    compiler = options.compiler.resolve()

    with TemporaryDirectory(prefix="aila darwin данные ") as directory:
        work = Path(directory)
        if options.rewrite:
            check_rewrite(options, compiler, work)
            return
        obj = work / "program.o"
        image = work / "program"
        label = "Darwin arm64 text with Linux POSIX fixture"

        def build(source, output, *flags):
            invoke(compiler, "--emit-object", "--target", target, source, "-o", obj, *flags)
            linux_link(options, work, output, *text_and_relocation(obj))

        def run(_runner, output, *arguments, status=0, cwd=None):
            return invoke(options.qemu, "-L", options.sysroot, output, *arguments, status=status, cwd=cwd)

        def fixture(command, *arguments, status=0, cwd=None):
            if command == compiler:
                source, flag, output, target_flag, selected, *profile = arguments
                assert (flag, target_flag, selected) == ("-o", "--target", label)
                build(source, output, *profile)
                return None
            return run(command, *arguments, status=status, cwd=cwd)

        hello = project / "examples/script/hello.aila"
        for profile in ((), ("--release",)):
            build(hello, image, *profile)
            assert run(None, image).stdout == "Привет, Aila!\n".encode()

        # This stub checks the actual Mach-O relocations and load commands.
        # The runtime checks above use the full implementation on QEMU.
        stub = work / "link-fixture.c"
        stub.write_text(
            "extern void aila_darwin_start(const void *, void *);\n"
            "long long aila_darwin_syscall(long long a, long long b, long long c, long long d,"
            " long long e, long long f, long long number) { return a+b+c+d+e+f+number; }\n"
            "int main(void) { aila_darwin_start(0, 0); return 2; }\n"
        )
        stub_obj = work / "fixture.o"
        invoke(options.clang, "--target=arm64-apple-macos11", "-c", stub, "-o", stub_obj)
        tbd = work / "libSystem.tbd"
        tbd.write_text("--- !tapi-tbd\ntbd-version: 4\ntargets: [ arm64-macos ]\n"
                       "install-name: /usr/lib/libSystem.B.dylib\n...\n")
        macho = work / "linked-macho"
        invoke(options.macho_linker, "-arch", "arm64", "-platform_version", "macos", "11.0", "11.0",
               "-adhoc_codesign", "-e", "_main", obj, stub_obj, tbd, "-o", macho)
        check_executable(macho)
        print("Mach-O arm64 object and executable layout passed.")

        source = work / "fixture.aila"
        source.write_text(
            'import { executablePath } from "std/os/macos/path";\n'
            "const count = executablePath(5000, 4096);\n"
            "if (count <= 0 || memory[5000 + count] !== 0) { fail(); }\n"
            "let index = 0;\n"
            "while (index < count) { write(memory[5000 + index]); index = index + 1; }\n"
        )
        build(source, image)
        from_path = invoke(options.qemu, "-0", "aila", "-L", options.sysroot, image, cwd="/")
        assert from_path.stdout.decode() == str(image.resolve()), from_path

        check_linux_files(fixture, compiler, options.qemu, label, work, source, image)
        check_linux_ownership(fixture, compiler, options.qemu, label, work, source, image,
                              project / "tests/native")
        check_linux_process(fixture, compiler, options.qemu, label, work, source, image)
        print(f"{label} passed under QEMU.")
        if options.zig:
            sdk, environment = check_native_driver(options, compiler, work, hello)
            if options.ffi_sysroot:
                check_macos_ffi(options, compiler, work, sdk, environment)


if __name__ == "__main__":
    main()

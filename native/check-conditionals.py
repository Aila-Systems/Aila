"""Exercise target selection in each compiler pass and inspect the original locations."""

import json
import os
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "native/aila"
COMPILER = Path(os.environ.get("AILAC", ROOT / "target/native/ailac")).resolve()
HOST = "x86_64-unknown-linux-gnu"
ARM = "aarch64-unknown-linux-gnu"
WINDOWS = "x86_64-pc-windows-msvc"


def invoke(*args, status=0, stdin=None):
    process = subprocess.run(args, input=stdin, capture_output=True, timeout=30)
    assert process.returncode == status, (args, process)
    return process


def check_error(path, target, code, line, column=None):
    failure = invoke(COMPILER, "--check", path, "--diagnostics=json", "--target", target, status=2)
    assert not failure.stdout
    diagnostic = json.loads(failure.stderr)
    assert diagnostic["code"] == code, diagnostic
    assert diagnostic["target"] == target and diagnostic["path"] == str(path), diagnostic
    location = diagnostic["range"]["start"]
    assert location["line"] == line, diagnostic
    if column is not None:
        assert location["column"] == column, diagnostic


def build_cache_result(manifest, output):
    result = invoke(CLI, "build", "--manifest-path", manifest, "--target-dir", output,
                    "--target", HOST, "--timings", "--diagnostics=json")
    reports = [json.loads(line) for line in result.stderr.splitlines()]
    [cache] = [report for report in reports if report["phase"] == "artifact-cache"]
    return cache


with tempfile.TemporaryDirectory(prefix="aila-conditional-") as directory:
    root = Path(directory)
    src = root / "src"
    src.mkdir()
    manifest = root / "aila.toml"
    manifest.write_text('[package]\nname = "conditional"\nversion = "0.1.0"\nmode = "raw"\n')
    main = src / "main.aila"
    main.write_text('''#[if target=windows]
import { label } from "./windows.aila";
#[elif target=linux]
import { label } from "./linux.aila";
#[else]
import { label } from "./absent.aila";
#[endif]

// #[endif] is a comment
/* #[if target=unknown] */
function marker() -> i64 {
    #[if arch=x86_64] return 88; #[elif arch=aarch64] return 65; #[else] return 82; #[endif]
}
write(label()); write(marker()); write("#[endif]\\n");
''')
    (src / "linux.aila").write_text('''#[if target=linux]
export function label() -> i64 { return 76; }
#[else]
export function neverSelected() -> i64 { return 82; }
#[endif]
''')
    (src / "windows.aila").write_text('export function label() -> i64 { return 87; }\n')

    for target, unit in ((HOST, "linux"), (ARM, "linux"), (WINDOWS, "windows")):
        invoke(CLI, "check", "--manifest-path", manifest, "--target", target)
        paths = invoke(COMPILER, "--dependencies", main, "--target", target).stdout.split(b"\0")
        local = {Path(os.fsdecode(path)).name for path in paths if path.startswith(os.fsencode(src))}
        assert local == {"main.aila", unit + ".aila"}, (target, paths)

    native = root / "native"
    explicit = root / "explicit"
    invoke(COMPILER, main, "-o", native)
    invoke(COMPILER, main, "-o", explicit, "--target", HOST)
    assert native.read_bytes() == explicit.read_bytes()
    assert invoke(native).stdout == b"LX#[endif]\n"
    inline = invoke(COMPILER, "-", "-o", root / "inline",
                    stdin=b'#[if target=linux] write("ok"); #[endif]')
    assert invoke(root / "inline").stdout == b"ok" and not inline.stderr
    unavailable = invoke(COMPILER, main, "-o", root / "unavailable", "--target", "aarch64-apple-darwin",
                         "--diagnostics=json", status=2)
    assert json.loads(unavailable.stderr)["code"] == "TARGET002"
    assert not (root / "unavailable").exists()

    cache_root = root / "cache"
    assert build_cache_result(manifest, cache_root)["result"] == "miss"
    published = cache_root / HOST / "debug/conditional"
    first = published.stat()
    (src / "windows.aila").write_text('export function label() -> i64 { return 90; }\n')
    assert build_cache_result(manifest, cache_root)["result"] == "hit"
    current = published.stat()
    assert (current.st_ino, current.st_mtime_ns) == (first.st_ino, first.st_mtime_ns)
    linux = src / "linux.aila"
    linux.write_text(linux.read_text().replace("return 76;", "return 78;"))
    active_change = build_cache_result(manifest, cache_root)
    assert active_change["result"] == "miss" and active_change["path"] == str(linux), active_change
    assert invoke(published).stdout == b"NX#[endif]\n"
    main.write_text(main.read_text().replace("return 65;", "return 67;"))
    physical_change = build_cache_result(manifest, cache_root)
    assert physical_change["result"] == "miss" and physical_change["path"] == str(main), physical_change
    clean_root = root / "clean"
    assert build_cache_result(manifest, clean_root)["result"] == "miss"
    assert published.read_bytes() == (clean_root / HOST / "debug/conditional").read_bytes()

    forward = root / "forward.aila"
    forward.write_text('''#[if target=linux]
class Forward extends Base {
    init() { super.init(); }
    public method selected(view self) -> i64 {
        #[if arch=x86_64] return 79; #[else] return 65; #[endif]
    }
}
#[endif]
#[if target=linux]
open class Base { init() {} }
#[endif]
const instance = new Forward();
write(instance.selected());
''')
    invoke(COMPILER, forward, "-o", root / "forward")
    assert invoke(root / "forward").stdout == b"O"

    api = root / "api.aila"
    api.write_text('''record Reading { value: i64 }
#[if target=windows]
class WindowsDevice {
    init() {}
    public method marker(view self) -> i64 { return 1; }
}
state WindowsState[i64]: Reading;
transition inspect() reads WindowsState[0] { if (WindowsState[0].value > 0) {} }
#[else]
class LinuxDevice {
    init() {}
    public method marker(view self) -> i64 { return 2; }
}
state LinuxState[i64]: Reading;
transition inspect() reads LinuxState[0] { if (LinuxState[0].value > 0) {} }
#[endif]
''')
    for target, selected, other in ((HOST, b"Linux", b"Windows"), (WINDOWS, b"Windows", b"Linux")):
        objects = invoke(COMPILER, "--object-api", api, "--target", target).stdout
        reads = invoke(COMPILER, "--state-reads", api, "--target", target).stdout
        assert selected + b"Device" in objects and other + b"Device" not in objects, objects
        assert selected + b"State" in reads and other + b"State" not in reads, reads

    ownership = root / "ownership.aila"
    ownership.write_text('''import { bufferLength, freeze } from "std/bytes";
const b = Buffer.bytes(16);
#[if target=windows]
freeze(give b);
#[endif]
bufferLength(use b);
''')
    invoke(COMPILER, "--safe", "--check", ownership, "--target", HOST)
    check_error(ownership, WINDOWS, "OWN007", 6)

    malformed = root / "malformed.aila"
    cases = (
        ("#[if target=linux\n", "CFG001", 1, 1),
        ("#[select target=linux]\n", "CFG002", 1, 1),
        ("#[endif]\n", "CFG003", 1, 1),
        ('write("ёж"); #[if target=linux]\nwrite("b");\n', "CFG004", 1, 14),
        ("const n = 1 + #[if target=linux] 2 #[endif];\n", "CFG005", 1, 15),
        ("function f(#[if target=linux]n#[endif]) {}\n", "CFG005", 1, 12),
        ("import { a } from #[if target=linux]\"absent.aila\"#[endif];\n", "CFG005", 1, 19),
        ("#[if target=linux]\nfunction f() {\n#[endif]\n}\n", "CFG005", 3, 1),
        ("function f() {\n#[if target=linux]\n}\n#[endif]\n", "CFG005", 3, 1),
        ("#[if target=linux]\n#[else]\n#[else]\n#[endif]\n", "CFG006", 3, 1),
        ("#[if target=windows]\n#[else]\n#[elif arch=x86_64]\n#[endif]\n", "CFG007", 3, 1),
        ("#[if os=linux]\n#[endif]\n", "CFG008", 1, 1),
        ("#[if target=windows]\n#[if target=windwos]\n#[endif]\n#[endif]\n", "CFG009", 2, 1),
    )
    for fixture, code, line, column in cases:
        malformed.write_bytes(fixture.replace("\n", "\r\n").encode())
        check_error(malformed, HOST, code, line, column)
    malformed.write_text("#[endif]\n")
    human = invoke(COMPILER, "--check", malformed, status=2).stderr.decode()
    assert f"{malformed}:1:1:" in human and f"[target {HOST}]" in human, human

    messy = b'''function show(){ #[if target  = linux] write("linux"); #[else] write("windows"); #[endif] }
// #[elif arch=z80]
show(); write("#[endif]");
'''
    formatted = invoke(CLI, "fmt", "--target", HOST, "-", stdin=messy).stdout
    assert invoke(CLI, "fmt", "--target", WINDOWS, "-", stdin=formatted).stdout == formatted
    assert b'    #[if target=linux]\n        write("linux");\n' in formatted, formatted
    assert b'    #[else]\n        write("windows");\n    #[endif]\n' in formatted, formatted
    assert b'// #[elif arch=z80]' in formatted and b'write("#[endif]");' in formatted
    assert invoke(CLI, "fmt", "-", stdin=b"#[if target=linux]\n", status=2).stderr
    core = b"#[if target=madeup] remains a Core comment\nrule start\n  halt\n"
    assert invoke(CLI, "fmt", "--dialect", "core", "-", stdin=core).stdout == core
    print("Conditional branches select the same units, declarations and state for each compiler pass.")

"""Compare asm expansion through the public compiler and independently check the output."""

import json
import subprocess


EMITTER = """\
export function bytes(word: i64, size: i64) {
    let remaining = size;
    let value = word;
    while (remaining > 0) {
        write(value % 256);
        value = value / 256;
        remaining = remaining - 1;
    }
}
export function emitX86AsmImmediate(word: i64, size: i64, value: i64, width: i64, line: i64, column: i64) {
    if (line < 1 || column < 1 || (width !== 32 && width !== 64)) { fail(); }
    let bits = value;
    if (bits < 0) { bits = bits + 4294967296i64; }
    bytes(word, size);
    bytes(bits, 4);
}
export function call(target: i64) { write("C"); write(target); }
export function jump(target: i64) { write("J"); write(target); }
export function branch(opcode: i64, target: i64) { write("B"); write(opcode); write(target); }
export function armMove(dst: i64, src: i64) { write("M"); write(dst); write(src); }
export function armJump(target: i64) { write("b"); write(target); }
export function armCall(target: i64) { write("l"); write(target); }
export function armRet() { write("r"); }
export function rvMove(dst: i64, src: i64) { write("V"); write(dst); write(src); }
export function rvJump(target: i64) { write("j"); write(target); }
export function rvCall(target: i64) { write("c"); write(target); }
export function rvRet() { write("t"); }
"""

SOURCE = """\
import { bytes as emitX86AsmBytes, emitX86AsmImmediate, call, jump, branch,
    armMove, armJump, armCall, armRet, rvMove, rvJump, rvCall, rvRet } from "./asm-emitter.aila";

function immediate(value: i64) -> i64 {
    memory[123] = memory[123] + 1;
    return value;
}

function failingImmediate() -> i64 { throw 47; }

function mixed(target: i64) {
    !#asm x86_64
        mov r10d, ${immediate(34)}
        mov r8, -1
        xor r9d, r9d
        mov rax, [rsp - 8]
        mov rax, [r13]
        mov rsi, [r9 + 127]
        mov rsi, [r9 + 128]
        lea r8, [rax + ${immediate(
            4096
        )}
        ]
    !#asm
    !#asm
        call ${target}
        je ${target}
        jge ${target}
        jg ${target}
        jmp
            ${target}
    !#asm
    !#asm aarch64
        mov x0, xzr
        b ${target}
        bl ${target}
        ret
    !#asm
    !#asm riscv64
        mv x10, x8
        j ${target}
        call ${target}
        ret
    !#asm
    !#asm
    !#asm
}

mixed(65);
if (memory[123] !== 2) { fail(); }
try {
    !#asm
        mov r8, ${failingImmediate()}
    !#asm
    fail();
} catch (error) {
    if (error !== 47) { fail(); }
}
write(10);
"""

EXPECTED = (
    bytes.fromhex("41 ba 22 00 00 00 49 c7 c0 ff ff ff ff 45 31 c9 48 8b 44 24 f8 49 8b 45 00")
    + bytes.fromhex("49 8b 71 7f 49 8b b1 80 00 00 00 4c 8d 80 00 10 00 00")
    + b"CAB\x84AB\x8dAB\x8fAJAM\x00\x1fbAlArV\x0a\x08jAcAt\n"
)

DIAGNOSTICS = (
    ("!#unknown\n!#unknown\n", "ASM001", 1, 1),
    ("!#asm unknown\n!#asm\n", "ASM002", 1, 7),
    ("function test() {\n    !#asm\n}\n", "ASM003", 2, 5),
    ("!#asm\n    nop\n!#asm\n", "ASM004", 2, 5),
    ("!#asm\n    xor r16d, eax\n!#asm\n", "ASM005", 2, 9),
    ("!#asm\n    mov rax, [eax]\n!#asm\n", "ASM005", 2, 5),
    ("!#asm\n    mov r8, 5u64\n!#asm\n", "ASM005", 2, 13),
    ("!#asm\n    mov r8, 2147483648\n!#asm\n", "ASM006", 2, 13),
    ("!#asm\n    mov eax, -2147483649\n!#asm\n", "ASM006", 2, 14),
    ("!#asm\n    xor eax, eax xor eax, eax\n!#asm\n", "ASM007", 2, 18),
    ("!#asm\n    mov r8, 2147483648 eax\n!#asm\n", "ASM007", 2, 24),
    (
        "function emitX86AsmImmediate(word, count, value: i64, width, line, column) {\n"
        "    write(value);\n"
        "}\n"
        "!#asm x86_64\n"
        '    mov r8, ${Bytes("wrong")}\n'
        "!#asm\n",
        "TYPE001", 5, 15,
    ),
)


def run(*arguments):
    return subprocess.run(arguments, capture_output=True, timeout=60)


def check_asm(profile, work, compiler, reference=None, target=(), runner=()):
    (work / "asm-emitter.aila").write_text(EMITTER)
    source = work / "asm-probe.aila"
    source.write_text(SOURCE)
    output = work / ("asm-output.exe" if target and target[-1].endswith("msvc") else "asm-output")
    flags = ("--release",) if profile == "release" else ()
    compilers = (reference, compiler) if reference is not None else (compiler,)
    for tool in compilers:
        built = run(tool, *target, *flags, source, "-o", output)
        assert built.returncode == 0, built
        if runner is not None:
            executed = run(*runner, output)
            assert (executed.returncode, executed.stdout, executed.stderr) == (0, EXPECTED, b""), executed

    for content, code, line, column in DIAGNOSTICS:
        source.write_text(content)
        for tool in compilers:
            rejected = run(tool, *target, *flags, "--check", "--diagnostics=json", source)
            assert rejected.returncode == 2 and not rejected.stdout, rejected
            diagnostic = json.loads(rejected.stderr)
            assert diagnostic["code"] == code and diagnostic["path"] == str(source), diagnostic
            assert diagnostic["range"]["start"] == {"line": line, "column": column}, diagnostic
    execution = "PASS" if runner is not None else "NOT_RUN (no runner)"
    selected = target[-1] if target else "native"
    print(f"{selected} {profile}: three asm ISAs and {len(DIAGNOSTICS)} diagnostics PASS, execution {execution}", flush=True)

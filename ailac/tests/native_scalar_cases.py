"""Source programs shared by the Linux native backend checks."""

SCALAR_CASES = (
    ("recursive calls", """
function fib(n) { if (n < 2) { return n; } return fib(n - 1) + fib(n - 2); }
function choose(a, b, c, d, e, f, g, h) { return a + b + c + d + e + f + g + h; }
if (fib(11) !== 89 || choose(1,2,3,4,5,6,7,8) !== 36) { fail(); }
write("calls");
""", (), b"", 0, b"calls", b""),
    ("binary echo", 'let b = read(); while (b >= 0) { memory[1048575] = b; write(memory[1048575]); b = read(); }',
     (), bytes(range(256)) * 67, 0, bytes(range(256)) * 67, b""),
    ("arguments", """
if (argument(-1, -1) !== -1 || argument(2, 12) !== 0 || memory[12] !== 0) { fail(); }
const length = argument(1, 1000);
let offset = 0;
while (offset < length) { write(memory[1000 + offset]); offset = offset + 1; }
if (memory[1000 + length] !== 0) { fail(); }
""", ("аргумент 🚀", ""), b"", 0, "аргумент 🚀".encode(), b""),
    ("signed arithmetic and recovery", """
const zero = read();
const minimum = 2147483648 * 65536 * 65536;
if (minimum >= 0 || minimum - 1 <= 0 || -65537 % 65536 !== -1 || -65537 / 65536 !== -1) { fail(); }
try { write(9 / zero); fail(); } catch (reason) { if (reason !== -1005) { throw reason; } }
try { write(minimum % -1); fail(); } catch (reason) { if (reason !== -1006) { throw reason; } }
try { write(memory[-1]); fail(); } catch (reason) { if (reason !== -1004) { throw reason; } }
write("errors");
""", (), b"\0", 0, b"errors", b""),
    ("checked integer widths", """
const small = i8(read());
const maximum = 18446744073709551615u64;
const high = u64ShiftLeft(1u64, 63);
if (small !== 127i8 || small / 5i8 !== 25i8 || small % 5i8 !== 2i8) { fail(); }
if (i16(-112i8) * 2i16 !== -224i16 || u32(0xffffu16) + 1u32 !== 65536u32) { fail(); }
if (maximum / high !== 1u64 || maximum % high !== 0x7fffffffffffffffu64 || maximum <= high) { fail(); }
if (u64ShiftRight(maximum, 63) !== 1u64 || u64And(u64Or(64u64, 1u64), 255u64) !== 65u64) { fail(); }
try { const overflow = small + 1i8; fail(); } catch (reason) { if (reason !== -34) { throw reason; } }
try { const overflow = maximum + 1u64; fail(); } catch (reason) { if (reason !== -34) { throw reason; } }
try { const overflow = maximum * 2u64; fail(); } catch (reason) { if (reason !== -34) { throw reason; } }
try { const underflow = 0u64 - 1u64; fail(); } catch (reason) { if (reason !== -34) { throw reason; } }
try { const invalid = u64ShiftLeft(1u64, -1); fail(); } catch (reason) { if (reason !== -34) { throw reason; } }
write("integers");
""", (), b"\x7f", 0, b"integers", b""),
    ("atomic cells", """
memory[1048575] = 65;
write(atomicAdd(1048575, 1));
write(atomicSwap(1048575, 67));
write(memory[1048575]);
try { atomicAdd(-1, 0); fail(); } catch (reason) { if (reason !== -1004) { throw reason; } }
""", (), b"", 0, b"ABC", b""),
    ("unwinding preserves caller slots and memory", """
function inner() { memory[100] = 33; write("before"); throw -65537; }
function bridge(x) { const extra = 100; return x + extra + inner(); }
function recover(x) {
    try { bridge(x); fail(); } catch (reason) { if (reason !== -65537) { throw reason; } return x; }
    return 0;
}
write(recover(65)); write(memory[100]); writeError("handled\\n");
""", (), b"", 0, b"beforeA!", b"handled\n"),
    ("uncaught exception", 'write("discarded"); throw (-2147483648 * 65536 * 65536);',
     (), b"", 2, b"", b"uncaught exception: -9223372036854775808\n"),
    ("fail discards stdout", 'write("discarded"); fail();',
     (), b"", 2, b"", b"program rejected its input (fail)\n"),
    ("return stack guard", 'function descend(x) { return 1 + descend(x); } write(descend(7));',
     (), b"", 2, b"", b"call stack overflow\n"),
)

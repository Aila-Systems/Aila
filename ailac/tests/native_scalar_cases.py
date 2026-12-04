"""Source programs shared by the native backend checks."""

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
    ("integer comparison branches preserve live values", """
function signedChoice(left: i64, right: i64) -> i64 {
    if (left < right) { return 7; }
    return 3;
}
function unsignedChoice(left: u64, right: u64) -> i64 {
    if (left < right) { return 11; }
    return 13;
}
function equalChoice(left: i64, right: i64) -> i64 {
    if (left === right) { return 17; }
    return 19;
}
function liveCondition(left: i64, right: i64) -> bool {
    const earlier = left < right;
    try {
        if (earlier) { throw 7; }
        return earlier;
    } catch (reason) {
        if (reason !== 7) { throw reason; }
        return earlier;
    }
}
const negative = read() - 128;
const high = 9223372036854775808u64 + u64(read());
if (signedChoice(negative, 1) !== 7 || signedChoice(1, negative) !== 3 ||
    unsignedChoice(high, 1u64) !== 13 || unsignedChoice(1u64, high) !== 11 ||
    equalChoice(negative, negative) !== 17 || equalChoice(1, negative) !== 19 ||
    !liveCondition(negative, 1) || liveCondition(1, negative)) { fail(); }
write("branches");
""", (), b"\x7f\x01", 0, b"branches", b""),
    ("register leaf remainder and checked fallback", """
function masked(value: i64) -> i64 {
    return i64(u64And(u64(value * 17 + 11), 65535u64));
}
function withRemainder(left: i64, right: i64) -> i64 {
    return (left * 73 + right * 31) % 131072 - 65536;
}
const supplied = read();
if (masked(supplied) !== 130 ||
    withRemainder(supplied - 106, 2) !== -72701 ||
    withRemainder(-9223372036854775808i64, 0) !== -65536) { fail(); }
const alive = supplied + 35;
try { if (masked(supplied - 8) === 0) { fail(); } fail(); }
catch (reason) { if (reason !== -34 || alive !== 42) { fail(); } }
write("leaf");
""", (), b"\x07", 0, b"leaf", b""),
    ("list append spans preserve growth and views", """
function item(index: i64, seed: i64) -> i64 { return (index * 73 + seed * 31) % 131072 - 65536; }
function fill(use list: List<i64>, first: i64, end: i64, seed: i64) {
    let index = first;
    while (index < end) {
        (use list).append(item(index, seed));
        index = index + 1;
    }
}
const list = new List<i64>(70);
const seed = read() - 13;
fill(use list, 5, 5, seed);
if (list.length() !== 0) { fail(); }
fill(use list, -1, 3, seed);
const prefix = list.slice(0, 4);
fill(use list, 3, 69, seed);
if (list.length() !== 70) { fail(); }
let index = 0;
while (index < list.length()) {
    if (list.at(index) !== item(index - 1, seed)) { fail(); }
    index = index + 1;
}
try { fill(use list, 69, 72, seed); fail(); }
catch (reason) { if (reason !== -28 || list.length() !== 70) { fail(); } }
(use list).set(1, 71);
if (prefix.length() !== 4 || prefix.at(1) !== item(0, seed)) { fail(); }

const first = new List<i64>(24);
fill(use first, 0, 4, seed);
const second = new List<i64>(16);
fill(use second, 9, 17, seed);
fill(use first, 4, 24, seed);
if (first.length() !== 24 || first.at(23) !== item(23, seed) ||
    second.length() !== 8 || second.at(7) !== item(16, seed)) { fail(); }
write("append");
""", (), b"\x07", 0, b"append", b""),
    ("fresh buffers retain ownership and length", """
import { appendByte, bufferByteAt, bufferLength, freeze } from "std/bytes";

function build(capacity: i64) -> Bytes {
    const first = Buffer.bytes(capacity);
    if (capacity + 5 + bufferLength(use first) !== capacity + 5) { fail(); }
    const second = Buffer.bytes(capacity);
    appendByte(use first, 65);
    appendByte(use second, 66);
    if (bufferLength(use first) !== 1 || bufferByteAt(use second, 0) !== 66) { fail(); }
    return freeze(give first);
}

const capacity = read();
const retained = Buffer.bytes(capacity);
appendByte(use retained, 67);
const frozen = build(capacity);
try {
    const first = Buffer.bytes(capacity);
    const second = Buffer.bytes(capacity);
    if (capacity + bufferLength(use second) !== capacity) { fail(); }
    appendByte(use first, 68);
    throw -711;
} catch (reason) { if (reason !== -711) { throw reason; } }
if (frozen !== Bytes("A") || bufferLength(use retained) !== 1 || bufferByteAt(use retained, 0) !== 67) { fail(); }
const reused = Buffer.bytes(capacity);
if (bufferLength(use reused) !== 0) { fail(); }
write("buffer");
""", (), b"\x07", 0, b"buffer", b""),
    ("division pair preserves operand identity and first fault", """
function quotientFirst(x: i64, y: i64) -> i64 { return 7 + x / y - x % y; }
function remainderFirst(x: i64, y: i64) -> i64 { return 7 + x % y - x / y; }
function separate(x: i64, y: i64) -> i64 {
    const quotient = x / y;
    let value = x + 1;
    return quotient + value % y;
}
const zero = read();
if (quotientFirst(39, 5) !== 10 || quotientFirst(-39, 5) !== 4 || quotientFirst(39, -5) !== -4 ||
    remainderFirst(-39, 5) !== 10 || separate(39, 5) !== 7) { fail(); }
const large = 4294967296i64 * 64 + 39;
if (quotientFirst(large, 4294967296i64) !== 32) { fail(); }
try { quotientFirst(39, zero); fail(); } catch (reason) { if (reason !== -1005) { throw reason; } }
try { remainderFirst(-9223372036854775808i64, -1); fail(); } catch (reason) {
    if (reason !== -1006) { throw reason; }
}
write("division");
""", (), b"\0", 0, b"division", b""),
    ("indexed reduction preserves order and faults", """
function sumIndexed(limit: i64) -> i64 {
    let total = 0;
    let index = 0;
    while (index < limit) {
        total = total + memory[100 + memory[100 + index]];
        index = index + 1;
    }
    return total;
}
function sumAndUpdate(limit: i64, increment: i64) -> i64 {
    let total = 0;
    let index = 0;
    while (index < limit) {
        const address = 100 + memory[100 + index];
        const value = memory[address];
        total = total + value;
        memory[address] = value + increment;
        index = index + 1;
    }
    return total;
}
memory[100] = 1;
memory[101] = 1;
memory[102] = 0;
if (sumAndUpdate(3, 5) !== 2 || memory[100] !== 6 || memory[101] !== 6 || memory[106] !== 5) { fail(); }
memory[100] = 1;
memory[101] = 1;
memory[103] = 8;
memory[104] = 8;
memory[105] = 8;
memory[106] = 0;
memory[108] = 10;
if (sumAndUpdate(6, 5) !== 47 || memory[100] !== 6 || memory[101] !== 6 ||
    memory[106] !== 5 || memory[108] !== 25) { fail(); }
memory[100] = 4;
memory[101] = 4;
memory[102] = -101;
memory[104] = 8;
try { sumAndUpdate(8, 3); fail(); } catch (reason) {
    if (reason !== -1004 || memory[104] !== 14) { throw reason; }
}
memory[0] = 10;
memory[1048575] = 20;
memory[100] = -100;
memory[101] = 1048475;
memory[102] = -100;
memory[103] = 1048475;
memory[104] = -100;
if (sumAndUpdate(5, 3) !== 82 || memory[0] !== 19 || memory[1048575] !== 26) { fail(); }
if (sumIndexed(5) !== 109 || memory[0] !== 19 || memory[1048575] !== 26) { fail(); }
memory[101] = 1048476;
try { sumAndUpdate(5, 3); fail(); } catch (reason) {
    if (reason !== -1004 || memory[0] !== 22 || memory[1048575] !== 26) { throw reason; }
}
memory[101] = 9223372036854775807i64;
try { sumIndexed(5); fail(); } catch (reason) { if (reason !== -1004) { throw reason; } }
write("indexed");
""", (), b"", 0, b"indexed", b""),
    ("sequential reduction preserves wrapping updates and span boundaries", """
function sumAndUpdate(first: i64, limit: i64, increment: i64, initial: i64) -> i64 {
    let total = initial;
    let index = first;
    while (index < limit) {
        const address = 700 + index;
        const value = memory[address];
        total = total + value;
        memory[address] = value + increment;
        index = index + 1;
    }
    return total;
}
function checkRange(first: i64, count: i64) {
    const largest = 9223372036854775807i64;
    const initial = -9223372036854775808i64;
    const increment = 17;
    let index = 0;
    while (index < 96) {
        memory[700 + index] = largest - index;
        index = index + 1;
    }
    const expected = initial + count * (largest - first) - count * (count - 1) / 2;
    const limit = first + count;
    if (sumAndUpdate(first, limit, increment, initial) !== expected) { fail(); }
    index = 0;
    while (index < 96) {
        let value = largest - index;
        if (index >= first && index < limit) { value = value + increment; }
        if (memory[700 + index] !== value) { fail(); }
        index = index + 1;
    }
}
let cells = 0;
while (cells < 70) {
    checkRange(3, cells);
    checkRange(4, cells);
    cells = cells + 1;
}
write("sequential");
""", (), b"", 0, b"sequential", b""),
    ("matched scalar returns preserve values, ownership and unwind", """
import { appendByte, bufferByteAt } from "std/bytes";

function choose(take buffer: Buffer<Byte>, value: i64, rejected: bool, fault: bool) -> Result<i64, i64> {
    appendByte(use buffer, 65);
    if (fault) { throw -37; }
    if (rejected) { return Result<i64, i64>.Err(value); }
    return Result<i64, i64>.Ok(value);
}

function consume(value: i64, rejected: bool, fault: bool) -> i64 {
    const buffer = Buffer.bytes(1);
    const result = choose(give buffer, value, rejected, fault);
    match result {
        Err(reason) { memory[800] = 1; return reason; }
        Ok(actual) { memory[800] = 2; return actual; }
    }
}

function stored(value: i64, rejected: bool) -> Result<i64, i64> {
    if (rejected) { return Result<i64, i64>.Err(value); }
    return Result<i64, i64>.Ok(value);
}

function consumeStored(value: i64) -> i64 {
    match stored(value, false) {
        Ok(actual) { return actual; }
        Err(reason) { throw reason; }
    }
}

const smallest = -9223372036854775808i64;
const largest = 9223372036854775807i64;
const retained = Buffer.bytes(1);
appendByte(use retained, 71);
if (consume(smallest, true, false) !== smallest || memory[800] !== 1) { fail(); }
if (consume(largest, false, false) !== largest || memory[800] !== 2) { fail(); }
try { consume(largest, true, true); fail(); }
catch (reason) { if (reason !== -37 || memory[800] !== 2) { throw reason; } }
if (bufferByteAt(use retained, 0) !== 71) { fail(); }
if (consumeStored(smallest) !== smallest) { fail(); }

const saved = stored(largest, true);
match saved {
    Err(reason) { if (reason !== largest) { fail(); } }
    Ok(actual) { fail(); }
}
if (consume(smallest, false, false) !== smallest) { fail(); }
match saved {
    Ok(actual) { fail(); }
    Err(reason) { if (reason !== largest) { fail(); } }
}
write("scalar result");
""", (), b"", 0, b"scalar result", b""),
    ("dispatch and resource calls restore their caller on unwind", """
import { appendByte, bufferByteAt } from "std/bytes";
protocol Choice { method evaluate(view self, value: i64) -> i64; }
class KeepsValue {
    public method evaluate(view self, value: i64) -> i64 { return value + 1; }
}
class RaisesValue {
    public method evaluate(view self, value: i64) -> i64 { throw 0 - value; }
}
impl Choice for KeepsValue;
impl Choice for RaisesValue;

function takeAndDispatch(take value: Buffer<Byte>, view choice: Choice) -> i64 {
    return choice.evaluate(bufferByteAt(use value, 0));
}
function invokeChoice(view choice: Choice, value: i64) -> i64 {
    const temporary = Buffer.bytes(1);
    appendByte(use temporary, value);
    return takeAndDispatch(give temporary, view choice);
}
const keeps = new KeepsValue();
const raises = new RaisesValue();
const saved = Buffer.bytes(2);
appendByte(use saved, 65);
if (invokeChoice(view keeps, 40) !== 41) { fail(); }
try { invokeChoice(view raises, 42); fail(); }
catch (reason) {
    if (reason !== -42 || bufferByteAt(use saved, 0) !== 65) { fail(); }
}
appendByte(use saved, 66);
if (invokeChoice(view keeps, 41) !== 42) { fail(); }
write(bufferByteAt(use saved, 1));
""", (), b"", 0, b"B", b""),
    ("cached buffer allocation and nested cleanup", """
import { appendByte, bufferByteAt, bufferLength, freeze } from "std/bytes";

function frozenByte() -> Bytes {
    const temporary = Buffer.bytes(1);
    appendByte(use temporary, 65);
    return freeze(give temporary);
}
function useBuffers(capacity: i64, value: i64) -> i64 {
    const first = Buffer.bytes(capacity);
    if (bufferLength(use first) !== 0) { fail(); }
    appendByte(use first, value);
    {
        const second = Buffer.bytes(1);
        if (bufferLength(use second) !== 0) { fail(); }
        appendByte(use second, 66);
    }
    return bufferByteAt(use first, 0);
}

const frozen = frozenByte();
const kept = Buffer.bytes(1);
appendByte(use kept, 67);
let index = 0;
while (index < 300) {
    let capacity = 1;
    if (index % 17 === 0) { capacity = 4096; }
    const expected = index % 256;
    if (useBuffers(capacity, expected) !== expected) { fail(); }
    index = index + 1;
}
try { useBuffers(0, 68); fail(); }
catch (reason) { if (reason !== -2101) { throw reason; } }
if (useBuffers(1, 69) !== 69 || bufferByteAt(use kept, 0) !== 67 || frozen !== Bytes("A")) { fail(); }
write("buffers");
""", (), b"", 0, b"buffers", b""),
    ("UTF-8 reduction handles variable widths and invalid offsets", """
import { String, decodeUtf8 } from "std/string";
import { utf8Width } from "std/text";
function walk(view value: String, start: i64, limit: i64) -> i64 {
    let offset = start;
    let total = 0;
    while (offset < limit) {
        const scalar = value.scalarAt(offset);
        total = total + scalar;
        offset = offset + utf8Width(scalar);
    }
    return total;
}
const value: String = decodeUtf8(Bytes("Aé€🙂Z"));
const length = value.byteLength();
if (walk(view value, 0, length) !== 65 + 233 + 8364 + 128578 + 90 ||
    walk(view value, 1, 4) !== 233 + 8364 || walk(view value, length, length) !== 0) { fail(); }
let caught = false;
try { walk(view value, 2, length); } catch (reason) { caught = true; }
if (!caught) { fail(); }
write("utf8");
""", (), b"", 0, b"utf8", b""),
    ("local records and list snapshots", """
record Fields { x: i64; y: i64; z: i64; }
function weighted(value: Fields, extra: i64) -> i64 { return value.x + value.y * 3 + value.z * 7 + extra; }
function local(x: i64, y: i64, z: i64) -> i64 {
    const value = Fields { x: x, y: y, z: z };
    return weighted(value, 2);
}
function escaping(x: i64, y: i64, z: i64) -> Fields {
    const value = Fields { x: x, y: y, z: z };
    if (weighted(value, 2) !== x + y * 3 + z * 7 + 2) { fail(); }
    return value;
}
const escaped = escaping(5, 6, 7);
if (local(5, 6, 7) !== 74 || escaped.z !== 7) { fail(); }
const list = new List<i64>(6);
(use list).append(11);
(use list).append(12);
const initial = list.slice(0, 2);
(use list).append(13);
(use list).append(14);
(use list).append(15);
(use list).append(16);
if (initial.length() !== 2 || initial.at(1) !== 12 || list.length() !== 6 || list.at(5) !== 16) { fail(); }
let full = false;
try { (use list).append(17); } catch (reason) { if (reason !== -28) { throw reason; } full = true; }
if (!full || list.length() !== 6) { fail(); }
write("aggregates");
""", (), b"", 0, b"aggregates", b""),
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

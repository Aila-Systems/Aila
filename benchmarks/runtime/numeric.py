"""Specialize the AILang numeric kernels and calculate their expected digests."""

from functools import lru_cache
from pathlib import Path
import struct


SIGNED = ("i8", "i16", "i32", "i64")
UNSIGNED = ("u8", "u16", "u32", "u64")
FLOATS = ("f32", "f64")
OPERATIONS = {
    **{kind: ("arithmetic", "compare", "convert", "div", "rem") for kind in SIGNED + UNSIGNED},
    **{kind: ("arithmetic", "compare", "convert", "div") for kind in FLOATS},
}
KERNELS = tuple(f"{kind}-{operation}" for kind, operations in OPERATIONS.items() for operation in operations)


def limits(kind):
    bits = int(kind[1:])
    if kind in SIGNED:
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


def integer_kernels(kind):
    low, high = limits(kind)
    signed = kind in SIGNED
    pivot = 0 if signed else high // 2
    numerator = f"let first = {high - 95}{kind} + {kind}(seed % 64);"
    if signed:
        numerator += f"\n    if (seed % 2 === 1) {{ first = {low}{kind} + {kind}(seed % 64); }}"
    denominator = f"let divisor = {kind}(seed % 5 + 2);"
    if signed:
        denominator += "\n    if (seed % 4 >= 2) { divisor = -divisor; }"
    to_bits = "u64FromBits(i64(value))" if kind != "u64" else "value"
    arithmetic = f"""
    const limit = {high // 2}{kind};
    const step = {kind}(seed % 2 + 1);
    let value = {kind}(seed % 31);
    let iteration = 0;
    while (iteration < work) {{
        value = value * 2{kind} + step - 1{kind};
        if (value >= limit) {{ value = value - limit; }}
        iteration = iteration + 1;
    }}
    return i64(value);
"""
    compare = f"""
    const pivot = {pivot}{kind};
    const up = {kind}(seed % 5 + 2);
    const down = {kind}(seed % 7 + 3);
    let value = pivot - {kind}(seed % 13 + 1);
    let hits = 0;
    let iteration = 0;
    while (iteration < work) {{
        if (value < pivot) {{ value = value + up; hits = hits + 1; }}
        else {{ value = value - down; }}
        iteration = iteration + 1;
    }}
    return hits * 256 + i64(u64And({to_bits}, 255u64));
"""
    if kind == "i64":
        first = "const first = 9223372036854775552u64 + u64(seed % 64);"
        step = "1u64"
        span = "32u64"
        converted = "u64FromBits(i64(raw))"
    else:
        first = f"let first = {min(high, (1 << 63) - 1) - 95}i64 + seed % 64;"
        if signed:
            first += f"\n    if (seed % 2 === 1) {{ first = {low}i64 + seed % 64; }}"
        step = "1"
        span = "32"
        converted = f"u64FromBits(i64({kind}(raw)))" if kind != "u64" else "u64(raw)"
    convert = f"""
    {first}
    const past = first + {span};
    let raw = first;
    let total = 0;
    let iteration = 0;
    while (iteration < work) {{
        total = total + i64(u64And({converted}, 255u64));
        raw = raw + {step};
        if (raw === past) {{ raw = first; }}
        iteration = iteration + 1;
    }}
    return total;
"""
    kernels = {"arithmetic": arithmetic, "compare": compare, "convert": convert}
    for name, operator in (("div", "/"), ("rem", "%")):
        kernels[name] = f"""
    {numerator}
    const past = first + 32{kind};
    {denominator}
    let input = first;
    let total = 0;
    let iteration = 0;
    while (iteration < work) {{
        const value = input {operator} divisor;
        total = total + i64(u64And({to_bits}, 255u64));
        input = input + 1{kind};
        if (input === past) {{ input = first; }}
        iteration = iteration + 1;
    }}
    return total;
"""
    return kernels


def float_kernels(kind):
    suffix = "f32" if kind == "f32" else ""
    threshold = 16777217 if kind == "f32" else 9007199254740993
    arithmetic = f"""
    const step = {kind}(seed % 2 + 1) * 0.125{suffix};
    let value = {kind}(seed % 127) * 0.125{suffix};
    let iteration = 0;
    while (iteration < work) {{
        value = value * 2.0{suffix} + step - 0.125{suffix};
        if (value >= 31.125{suffix}) {{ value = value - 31.125{suffix}; }}
        iteration = iteration + 1;
    }}
    return {kind}Bits(value);
"""
    compare = f"""
    const up = {kind}(seed % 5 + 2) * 0.125{suffix};
    const down = {kind}(seed % 7 + 3) * 0.125{suffix};
    let value = -{kind}(seed % 13 + 1) * 0.125{suffix};
    let hits = 0;
    let iteration = 0;
    while (iteration < work) {{
        if (value < 0.0{suffix}) {{ value = value + up; hits = hits + 1; }}
        else {{ value = value - down; }}
        iteration = iteration + 1;
    }}
    return u64Bits(u64Xor(u64(hits), u64FromBits({kind}Bits(value))));
"""
    division = f"""
    const divisor = {kind}(seed % 5 + 2) + 0.125{suffix};
    const first = {kind}(seed % 113 + 8) * 0.125{suffix};
    const past = first + 4.0{suffix};
    let input = first;
    let total = 0;
    let iteration = 0;
    while (iteration < work) {{
        const bits = {kind}Bits(input / divisor);
        total = total + i64(u64And(u64FromBits(bits), 255u64));
        input = input + 0.125{suffix};
        if (input === past) {{ input = first; }}
        iteration = iteration + 1;
    }}
    return total;
"""
    convert = f"""
    const first = {threshold}i64 + seed;
    const past = first + 32;
    let raw = first;
    let total = 0;
    let iteration = 0;
    while (iteration < work) {{
        const bits = {kind}Bits({kind}(raw));
        total = total + i64(u64And(u64FromBits(bits), 255u64));
        raw = raw + 1;
        if (raw === past) {{ raw = first; }}
        iteration = iteration + 1;
    }}
    return total;
"""
    return {"arithmetic": arithmetic, "compare": compare, "convert": convert, "div": division}


def float_check(kind):
    suffix = "f32" if kind == "f32" else ""
    nan, infinity, negative_zero = ("0x7fc00000", "0x7f800000", "0x80000000") if kind == "f32" else (
        "0x7ff8000000000000i64", "0x7ff0000000000000i64", "-9223372036854775808i64"
    )
    return f"""function verify{kind.upper()}(seed: i64) {{
    const nan = {kind}FromBits({nan} + seed);
    const infinity = {kind}FromBits({infinity});
    const negativeZero = {kind}FromBits({negative_zero});
    const small = {kind}FromBits(seed + 1);
    const unordered = nan !== nan && !(nan < infinity) && !(infinity <= nan);
    const signedZero = negativeZero === 0.0{suffix} && 1.0{suffix} / negativeZero === -infinity;
    const subnormal = {kind}Bits(small + small) === 2 * (seed + 1);
    if (!unordered || !signedZero || !subnormal) {{ fail(); }}
}}"""


def ailang_source():
    harness = Path(__file__).with_name("numbers.ail").read_text()
    functions = []
    select = []
    run = []
    for kind, operations in OPERATIONS.items():
        kernels = float_kernels(kind) if kind in FLOATS else integer_kernels(kind)
        for operation in operations:
            index = len(functions)
            body = kernels[operation].strip("\n")
            function = f"{kind}{operation.title()}"
            functions.append(f"function {function}(work: i64, seed: i64) -> i64 {{\n{body}\n}}")
            select.append(f'    if (mode === Bytes("{kind}-{operation}")) {{ return {index}; }}')
            run.append(f"    if (kernel === {index}) {{ return {function}(work, seed); }}")
    selectors = (
        'function numericKernel(mode: Bytes) -> i64 {\n' + "\n".join(select) + "\n    throw -22;\n}\n\n"
        'function runNumbers(kernel: i64, work: i64, seed: i64) -> i64 {\n'
        + "\n".join(run) + "\n    throw -22;\n}\n"
    )
    checks = "\n\n".join(map(float_check, FLOATS))
    return harness.rstrip() + "\n\n" + checks + "\n\n" + "\n\n".join(functions) + "\n\n" + selectors


def float_bits(kind, value):
    return int.from_bytes(struct.pack("<f" if kind == "f32" else "<d", value), "little", signed=kind == "f64")


def periodic_total(values, work):
    cycles, tail = divmod(work, len(values))
    return cycles * sum(values) + sum(values[:tail])


def comparison(seed, work):
    up = seed % 5 + 2
    down = seed % 7 + 3
    value = -(seed % 13 + 1)
    # Once in [-down, up), each step rotates by up on a ring of up + down states.
    hits = 0
    while value < -down and work:
        value += up
        hits += 1
        work -= 1
    length = up + down
    cycles, tail = divmod(work, length)
    hits += cycles * down
    for _ in range(tail):
        if value < 0:
            value += up
            hits += 1
        else:
            value -= down
    return value, hits


@lru_cache(maxsize=1024)
def digest(kind, operation, seed, work):
    floating = kind in FLOATS
    if operation == "arithmetic":
        limit = 249 if floating else limits(kind)[1] // 2
        increment = seed % 2
        initial = seed % (127 if floating else 31)
        value = ((initial + increment) * pow(2, work, limit) - increment) % limit
        return float_bits(kind, value / 8) if floating else value
    if operation == "compare":
        value, hits = comparison(seed, work)
        if floating:
            return float_bits(kind, value / 8) ^ hits
        pivot = limits(kind)[1] // 2 if kind in UNSIGNED else 0
        return hits * 256 + ((value + pivot) & 255)
    if floating:
        if operation == "convert":
            first = (16777217 if kind == "f32" else 9007199254740993) + seed
            values = [float_bits(kind, first + offset) & 255 for offset in range(32)]
        else:
            first = seed % 113 + 8
            divisor = (seed % 5 + 2) * 8 + 1
            values = [float_bits(kind, (first + offset) / divisor) & 255 for offset in range(32)]
        return periodic_total(values, work)
    low, high = limits(kind)
    if operation == "convert":
        if kind == "i64":
            first = 9223372036854775552 + seed % 64
        elif kind in SIGNED and seed % 2:
            first = low + seed % 64
        else:
            first = min(high, (1 << 63) - 1) - 95 + seed % 64
        return periodic_total([(first + offset) & 255 for offset in range(32)], work)
    first = (low if kind in SIGNED and seed % 2 else high - 95) + seed % 64
    divisor = seed % 5 + 2
    if kind in SIGNED and seed % 4 >= 2:
        divisor = -divisor
    values = []
    for value in range(first, first + 32):
        quotient = abs(value) // abs(divisor)
        if (value < 0) != (divisor < 0):
            quotient = -quotient
        values.append((quotient if operation == "div" else value - quotient * divisor) & 255)
    return periodic_total(values, work)


def oracle(kernel, work, seed):
    kind, operation = kernel.split("-")
    return digest(kind, operation, seed, work), digest(kind, operation, seed, work // 20 + 1), seed


if __name__ == "__main__":
    print(ailang_source(), end="")

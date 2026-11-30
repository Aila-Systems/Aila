"""List direct memory cells, arena selectors, opcode literals, and machine emission."""

import bisect
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRIVIA = re.compile(r'''//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' ''', re.X)
ACCESS = re.compile(
    r"\b(memory)\s*\[|\b(arenaRead|arenaWrite|frontStorageIndex|frontCell|setFrontCell)\s*\("
)
OPCODE = re.compile(r"\b(?:op|opcode)\s*(===|!==|>=|<=|>|<)\s*(\d+)\b")
MACHINE_EMISSION = re.compile(r"\b(emitByte|emitBytes|armWord|rvWord)\s*\(")
ASM_MARKER = re.compile(r"^[ \t]*!#asm(?:[ \t]+([a-z0-9_]+))?[ \t]*$", re.M)
PAIRS = {"(": ")", "[": "]", "{": "}"}


def blank(match):
    return "".join("\n" if character == "\n" else " " for character in match[0])


def first_operand(source, start, closing):
    nested = [closing]
    for end in range(start, len(source)):
        character = source[end]
        if character in PAIRS:
            nested.append(PAIRS[character])
        elif character == nested[-1]:
            nested.pop()
            if not nested:
                return end
        elif character == "," and len(nested) == 1 and closing == ")":
            return end
    raise ValueError(f"unclosed operand at character {start}")


def accesses(source):
    for match in ACCESS.finditer(source):
        start = match.end()
        if match[1]:
            end = first_operand(source, start, "]")
            assignment = re.match(r"\s*=(?!=)", source[end + 1:])
            kind = "memory-write" if assignment else "memory-read"
        else:
            end = first_operand(source, start, ")")
            kind = match[2]
        yield match.start(), kind, " ".join(source[start:end].split())
    for match in OPCODE.finditer(source):
        yield match.start(), "opcode", f"{match[1]} {match[2]}"
    for match in MACHINE_EMISSION.finditer(source):
        start = match.end()
        end = first_operand(source, start, ")")
        yield match.start(), "machine-word", f"{match[1]} {' '.join(source[start:end].split())}"
    inside_block = False
    for match in ASM_MARKER.finditer(source):
        if not inside_block:
            position = source.index("!#", match.start(), match.end())
            yield position, "asm-block", match[1] or "x86_64"
        inside_block = not inside_block


def main():
    print("path\tline\tcolumn\tkind\toperand")
    for path in sorted((ROOT / "compiler").glob("**/*.aila")):
        if "target" in path.relative_to(ROOT).parts:
            continue
        source = TRIVIA.sub(blank, path.read_text())
        line_ends = [match.start() for match in re.finditer("\n", source)]
        for position, kind, value in sorted(accesses(source)):
            line = bisect.bisect_left(line_ends, position)
            column = position - (line_ends[line - 1] if line else -1)
            print(f"{path.relative_to(ROOT)}\t{line + 1}\t{column}\t{kind}\t{value}")


if __name__ == "__main__":
    main()

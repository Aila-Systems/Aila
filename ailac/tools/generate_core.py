"""Generate operand, control-flow and ownership tables for Core."""

import argparse
import csv
import re
from collections import defaultdict
from itertools import groupby
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "spec/core.tsv"
CATALOG = ROOT / "src/core/operands.aila"
INSTRUCTIONS = ROOT / "src/core/instructions.aila"
INTEGER_OPERATIONS = ROOT / "src/core/integer_operations.aila"
FLOAT_OPERATIONS = ROOT / "src/core/float_operations.aila"
ASSEMBLY = ROOT / "src/core/assembly.aila"
FIELDS = ("first", "second", "third")
LOWERED_FIELDS = tuple(f"lowered-{field}" for field in FIELDS)
OPERANDS = {
    "unused": "Unused",
    "slot": "Slot",
    "word": "Word",
    "target": "Target",
    "unsigned-width": "UnsignedWidth",
    "signed-width": "SignedWidth",
    "immediate": "Immediate",
    "signed-immediate": "SignedImmediate",
    "and-mask": "AndMask",
    "scope-depth": "ScopeDepth",
    "resource-kind": "ResourceKind",
    "state-io": "StateIo",
    "record-io": "RecordIo",
    "division-shift": "DivisionShift",
    "argument-count": "ArgumentCount",
    "invoke-argument-count": "InvokeArgumentCount",
    "task-signature": "TaskSignature",
    "result-tag": "ResultTag",
    "record-layout": "RecordLayout",
    "buffer-operation": "BufferOperation",
    "file-operation": "FileOperation",
    "socket-operation": "SocketOperation",
    "sequence-operation": "SequenceOperation",
    "table-operation": "TableOperation",
    "bytes-operation": "BytesOperation",
    "command-operation": "CommandOperation",
    "shared-cell-operation": "SharedCellOperation",
    "state-read-operation": "StateReadOperation",
    "trace-input-operation": "TraceInputOperation",
    "record-shape": "RecordShape",
    "slot-pair": "SlotPair",
}
TRANSFERS = {
    "next": "Next",
    "halt": "Halt",
    "raise": "Raise",
    "jump": "Jump",
    "branch": "Branch",
    "call": "Call",
    "apply": "Apply",
    "return": "Return",
    "open-handler": "OpenHandler",
    "close-handler": "CloseHandler",
    "spawn": "Spawn",
    "resource-call": "ResourceCall",
}
LABEL_TRANSFERS = {"jump", "branch", "call", "apply", "open-handler", "spawn", "resource-call"}
OWNERSHIP = {"none": "None", "attach": "Attach", "detach": "Detach", "cleanup": "Cleanup"}
SLOT_EFFECTS = {
    "opaque": ("Opaque", None),
    "none": ("None", ()),
    "read-first": ("ReadFirst", (0,)),
    "write-first": ("WriteFirst", (0,)),
    "unary": ("Unary", (0, 1)),
    "binary": ("Binary", (0, 1, 2)),
    "checked-unary": ("CheckedUnary", (0, 1)),
    "checked-binary": ("CheckedBinary", (0, 1, 2)),
    "required-unary": ("RequiredUnary", (0, 1)),
    "required-binary": ("RequiredBinary", (0, 1, 2)),
}


def load_roles(row, fields):
    values = tuple(row[field] for field in fields)
    if not any(values) and fields == FIELDS:
        return ()
    if not set(values) <= OPERANDS.keys():
        raise ValueError(f"invalid operand layout for {row['name']}: {values}")
    return values


def load_catalog(spec=SPEC):
    catalog = []
    codes = set()
    names = set()
    with spec.open(newline="") as source:
        rows = csv.DictReader(source, delimiter="\t")
        if rows.fieldnames != ["opcode", "name", *FIELDS, *LOWERED_FIELDS, "transfer", "may-raise", "ownership", "slot-effect", "assembly"]:
            raise ValueError(f"unexpected columns in {spec}")
        for row in rows:
            opcode, name = int(row["opcode"]), row["name"]
            wire = load_roles(row, FIELDS)
            lowered = load_roles(row, LOWERED_FIELDS)
            transfer = row["transfer"]
            may_raise = row["may-raise"]
            ownership = row["ownership"]
            slot_effect = row["slot-effect"]
            assembly = row["assembly"]
            if not 0 <= opcode < 2**32 or opcode in codes:
                raise ValueError(f"invalid or repeated opcode {opcode}")
            if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in names:
                raise ValueError(f"invalid or repeated name {name!r}")
            if assembly not in {"text", "wire-only", "internal"} or (assembly == "internal") == bool(wire):
                raise ValueError(f"invalid assembly visibility for {name}: {assembly}")
            if assembly == "text" and (len(name) > 8 or name == "rule"):
                raise ValueError(f"mnemonic is not a valid Core word: {name}")
            positions = [index for index, role in enumerate(lowered) if role == "target"]
            if transfer not in TRANSFERS or len(positions) != int(transfer in LABEL_TRANSFERS):
                raise ValueError(f"invalid control transfer for {name}: {transfer}")
            if wire and positions != [index for index, role in enumerate(wire) if role == "target"]:
                raise ValueError(f"wire and lowered target position differ for {name}")
            if may_raise not in {"yes", "no"}:
                raise ValueError(f"invalid exception effect for {name}: {may_raise}")
            if ownership not in OWNERSHIP or (ownership != "none" and wire):
                raise ValueError(f"invalid ownership effect for {name}: {ownership}")
            if slot_effect not in SLOT_EFFECTS:
                raise ValueError(f"invalid slot effect for {name}: {slot_effect}")
            checked_slots = slot_effect in {"checked-unary", "checked-binary"}
            if slot_effect != "opaque" and (checked_slots != (may_raise == "yes") or ownership != "none"):
                raise ValueError(f"slot effects must account for exceptional and ownership edges for {name}")
            if checked_slots and transfer != "next":
                raise ValueError(f"checked slot writes must fall through on success: {name}")
            if slot_effect in {"write-first", "unary", "binary", "required-unary"} and transfer != "next":
                raise ValueError(f"slot producer must fall through: {name}")
            expected_slots = SLOT_EFFECTS[slot_effect][1]
            actual_slots = tuple(i for i, role in enumerate(lowered) if role == "slot")
            if expected_slots is not None and actual_slots != expected_slots:
                raise ValueError(f"slot effect disagrees with operand layout for {name}")
            codes.add(opcode)
            names.add(name)
            catalog.append((opcode, name, wire, lowered, transfer, may_raise == "yes", ownership, slot_effect, assembly == "text"))
    return catalog


def layout_name(shape):
    return "".join(OPERANDS[role] for role in shape if role != "unused") or "NoOperands"


def opcode_test(codes):
    terms = []
    for _, items in groupby(enumerate(sorted(codes)), lambda pair: pair[1] - pair[0]):
        adjacent = [opcode for _, opcode in items]
        if len(adjacent) == 1:
            terms.append(f"opcode === {adjacent[0]}u32")
        else:
            terms.append(f"(opcode >= {adjacent[0]}u32 && opcode <= {adjacent[-1]}u32)")
    return " || ".join(terms)


def operand_lookup(name, layouts):
    lines = [f"export function {name}(opcode: u32) -> CoreOperandLayout {{"]
    for shape in sorted(layouts, key=layout_name):
        lines.append(f"    if ({opcode_test(layouts[shape])}) {{ return CoreOperandLayout.{layout_name(shape)}; }}")
    lines.extend(("    return CoreOperandLayout.Unknown;", "}", ""))
    return lines


def generate_operand_catalog(catalog):
    wire_roles, lowered_roles = defaultdict(list), defaultdict(list)
    for opcode, _, wire, lowered, *_ in catalog:
        if wire:
            wire_roles[wire].append(opcode)
        lowered_roles[lowered].append(opcode)
    ordered = sorted(wire_roles.keys() | lowered_roles.keys(), key=layout_name)
    names = [layout_name(shape) for shape in ordered]
    if len(set(names)) != len(ordered):
        raise ValueError("operand layouts must have distinct names")
    lines = [
        "// Generated by ailac/tools/generate_core.py from ailac/spec/core.tsv.",
        f"export enum CoreOperandRole {{ {', '.join(OPERANDS.values())} }}",
        f"export enum CoreOperandLayout {{ Unknown, {', '.join(names)} }}",
        "",
    ]
    lines.extend(operand_lookup("wireOperandLayout", wire_roles))
    lines.extend(operand_lookup("loweredOperandLayout", lowered_roles))
    for field_index, field in enumerate(FIELDS):
        lines.append(f"export function {field}Operand(layout: CoreOperandLayout) -> CoreOperandRole {{")
        for role, name in OPERANDS.items():
            matching = [layout_name(shape) for shape in ordered if shape[field_index] == role]
            if role != "unused" and matching:
                test = " || ".join(f"layout === CoreOperandLayout.{shape}" for shape in matching)
                lines.append(f"    if ({test}) {{ return CoreOperandRole.{name}; }}")
        lines.extend(("    return CoreOperandRole.Unused;", "}", ""))
    return "\n".join(lines)


def generate_instructions(catalog):
    by_transfer = defaultdict(list)
    by_target = defaultdict(list)
    by_ownership = defaultdict(list)
    by_slot_effect = defaultdict(list)
    operations = []
    may_raise = []
    for opcode, name, _, shape, transfer, raises, ownership, slot_effect, _ in catalog:
        operations.append((opcode, "".join(part.capitalize() for part in name.split("_"))))
        by_transfer[transfer].append(opcode)
        by_ownership[ownership].append(opcode)
        by_slot_effect[slot_effect].append(opcode)
        if "target" in shape:
            by_target[FIELDS[shape.index("target")]].append(opcode)
        if raises:
            may_raise.append(opcode)
    if len({name for _, name in operations}) != len(operations):
        raise ValueError("Core operation names must stay distinct after conversion to Aila identifiers")
    lines = [
        "// Generated by ailac/tools/generate_core.py from ailac/spec/core.tsv.",
        'import { CoreOperandField } from "./program.aila";',
        "",
        f"export enum CoreTransfer {{ Unknown, {', '.join(TRANSFERS.values())} }}",
        f"export enum CoreOwnership {{ {', '.join(OWNERSHIP.values())} }}",
        f"export enum CoreSlotEffect {{ {', '.join(name for name, _ in SLOT_EFFECTS.values())} }}",
        "export enum CoreOperation {",
        "    Unknown,",
    ]
    for start in range(0, len(operations), 8):
        names = [name for _, name in operations[start:start + 8]]
        lines.append(f"    {', '.join(names)},")
    lines.extend(("}", "", "export function instructionOperation(opcode: u32) -> CoreOperation {"))
    for opcode, name in operations:
        lines.append(f"    if (opcode === {opcode}u32) {{ return CoreOperation.{name}; }}")
    lines.extend(("    return CoreOperation.Unknown;", "}", ""))
    lines.append("export function instructionOpcode(operation: CoreOperation) -> u32 {")
    for opcode, name in operations:
        lines.append(f"    if (operation === CoreOperation.{name}) {{ return {opcode}u32; }}")
    lines.extend(("    throw -22;", "}", ""))
    lines.append("export function instructionTransfer(opcode: u32) -> CoreTransfer {")
    for transfer, kind in TRANSFERS.items():
        if by_transfer[transfer]:
            lines.append(f"    if ({opcode_test(by_transfer[transfer])}) {{ return CoreTransfer.{kind}; }}")
    lines.extend(("    return CoreTransfer.Unknown;", "}", ""))
    lines.append("export function instructionMayRaise(opcode: u32) -> bool {")
    lines.extend((f"    return {opcode_test(may_raise)};", "}", ""))
    lines.append("export function instructionOwnership(opcode: u32) -> CoreOwnership {")
    for effect, name in OWNERSHIP.items():
        if effect != "none" and by_ownership[effect]:
            lines.append(f"    if ({opcode_test(by_ownership[effect])}) {{ return CoreOwnership.{name}; }}")
    lines.extend(("    return CoreOwnership.None;", "}", ""))
    lines.append("export function instructionSlotEffect(opcode: u32) -> CoreSlotEffect {")
    for effect, (name, _) in SLOT_EFFECTS.items():
        if effect != "opaque" and by_slot_effect[effect]:
            lines.append(f"    if ({opcode_test(by_slot_effect[effect])}) {{ return CoreSlotEffect.{name}; }}")
    lines.extend(("    return CoreSlotEffect.Opaque;", "}", ""))
    lines.append("export function instructionTargetField(opcode: u32) -> CoreOperandField {")
    for field in FIELDS:
        if by_target[field]:
            lines.append(f"    if ({opcode_test(by_target[field])}) {{ return CoreOperandField.{field.title()}; }}")
    lines.extend(("    fail();", "    return CoreOperandField.First;", "}", ""))
    return "\n".join(lines)



def generate_integer_operations(catalog):
    actions = {"add": "Add", "sub": "Subtract", "mul": "Multiply", "div": "Divide", "rem": "Remainder"}
    typed = []
    for _, name, *_ in catalog:
        match = re.fullmatch(r"([ui])(8|16|32)?(add|sub|mul|div|rem)", name)
        if match:
            sign, bits, action = match.groups()
            typed.append((name.capitalize(), sign == "u", int(bits or 64), actions[action]))
    lines = [
        "// Generated by ailac/tools/generate_core.py from ailac/spec/core.tsv.",
        'import { CoreOperation } from "./instructions.aila";',
        "",
        f"export enum IntegerAction {{ None, {', '.join(actions.values())} }}",
        "",
    ]
    outputs = (
        ("integerAction", "IntegerAction", lambda row: f"IntegerAction.{row[3]}", "IntegerAction.None"),
        ("operationWidth", "i64", lambda row: str(row[2]), "64"),
        ("unsignedArithmetic", "bool", lambda row: str(row[1]).lower(), "false"),
    )
    for function, kind, value_for, default in outputs:
        groups = defaultdict(list)
        for row in typed:
            value = value_for(row)
            if value != default:
                groups[value].append(f"operation === CoreOperation.{row[0]}")
        lines.append(f"export function {function}(operation: CoreOperation) -> {kind} {{")
        for value, conditions in groups.items():
            lines.append(f"    if ({' || '.join(conditions)}) {{ return {value}; }}")
        lines.extend((f"    return {default};", "}", ""))
    lines.append("export function integerCoreOperation(action: IntegerAction, width: i64, unsigned: bool) -> CoreOperation {")
    for action, kind in actions.items():
        lines.append(f"    if (action === IntegerAction.{kind}) {{")
        for name, unsigned, width, row_kind in sorted(typed, key=lambda row: row[2]):
            if row_kind != kind:
                continue
            condition = "unsigned" if unsigned else "!unsigned"
            if width < 64:
                condition = f"{condition} && width === {width}"
            lines.append(f"        if ({condition}) {{ return CoreOperation.{name}; }}")
        lines.extend((f"        return CoreOperation.{action.capitalize()};", "    }"))
    lines.extend(("    return CoreOperation.Unknown;", "}", ""))
    return "\n".join(lines)



def generate_float_operations(catalog):
    actions = {"add": "Add", "sub": "Subtract", "mul": "Multiply", "div": "Divide", "neg": "Negate",
               "eq": "Equal", "lt": "Less", "le": "LessOrEqual"}
    names = {name for _, name, *_ in catalog}
    lines = [
        "// Generated by ailac/tools/generate_core.py from ailac/spec/core.tsv.",
        'import { CoreOperation } from "./instructions.aila";',
        "",
        f"export enum FloatAction {{ None, {', '.join(actions.values())} }}",
        "",
        "export function floatAction(operation: CoreOperation) -> FloatAction {",
    ]
    for suffix, action in actions.items():
        first, second = f"f32{suffix}", f"f64{suffix}"
        if first not in names or second not in names:
            raise ValueError(f"missing floating-point opcode for {action}")
        lines.append(f"    if (operation === CoreOperation.{first.capitalize()} || operation === CoreOperation.{second.capitalize()}) {{ return FloatAction.{action}; }}")
    lines.extend(("    return FloatAction.None;", "}", "", "export function singleFloatOperation(operation: CoreOperation) -> bool {"))
    condition = " || ".join(f"operation === CoreOperation.F32{suffix}" for suffix in actions)
    lines.extend((f"    return {condition};", "}", ""))
    lines.append("export function floatCoreOperation(action: FloatAction, single: bool) -> CoreOperation {")
    for suffix, action in actions.items():
        lines.append(f"    if (action === FloatAction.{action}) {{")
        lines.append(f"        if (single) {{ return CoreOperation.F32{suffix}; }}")
        lines.extend((f"        return CoreOperation.F64{suffix};", "    }"))
    lines.extend(("    return CoreOperation.Unknown;", "}", ""))
    return "\n".join(lines)


def generate_assembly(catalog):
    groups = defaultdict(list)
    for opcode, name, *_, visible in catalog:
        if visible:
            groups[len(name)].append((name, opcode))
    lines = [
        "// Generated by ailac/tools/generate_core.py from ailac/spec/core.tsv.",
        'import { byteLength } from "std/bytes";',
        "",
        "export function coreAssemblyOpcode(name: Bytes) -> i64 {",
        "    const length = byteLength(name);",
    ]
    for length, values in sorted(groups.items()):
        lines.append(f"    if (length === {length}) {{")
        for name, opcode in values:
            lines.append(f'        if (name === Bytes("{name}")) {{ return {opcode}; }}')
        lines.append("    }")
    lines.extend(("    return -1;", "}", ""))
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    check = parser.parse_args().check
    catalog = load_catalog()
    outputs = (
        (CATALOG, generate_operand_catalog(catalog)),
        (INSTRUCTIONS, generate_instructions(catalog)),
        (INTEGER_OPERATIONS, generate_integer_operations(catalog)),
        (FLOAT_OPERATIONS, generate_float_operations(catalog)),
        (ASSEMBLY, generate_assembly(catalog)),
    )
    for path, result in outputs:
        if check:
            if path.read_text() != result:
                raise SystemExit(f"{path} is out of sync with {SPEC}")
        else:
            path.write_text(result)


if __name__ == "__main__":
    main()

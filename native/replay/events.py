"""Decode the compiler's replay capture into typed events."""

from dataclasses import dataclass, field
import re

from model import INTEGER_TYPES, ReplayError, integer_range, qualified, read_json, require


ABSENT = object()
NAMED_TOKEN = re.compile(r"\s*([{},=]|[^\s{},=]+)")


@dataclass
class Snapshot:
    values: object
    version: int


@dataclass
class Transition:
    name: str
    status: int
    outcome: str
    before: dict = field(default_factory=dict)
    deltas: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Record:
    schema: str
    revision: int
    value_type: object
    values: dict


@dataclass
class Frame:
    number: int
    boundary: int
    input: Record | None = None
    transitions: dict = field(default_factory=dict)
    observations: list = field(default_factory=list)

    @property
    def input_schema(self):
        return self.input.schema if self.input else None

    @property
    def input_value(self):
        return self.input.values if self.input else None


@dataclass(frozen=True)
class Property:
    event: int
    boundary: int
    status: str
    code: int
    transition: str
    name: str | None


def named_record(line):
    tokens = iter(match[1] for match in NAMED_TOKEN.finditer(line))

    def fields():
        result = {}
        name = next(tokens, None)
        while name != "}":
            require(name is not None and name not in ("{", ",", "=") and name not in result,
                    "invalid field in replay record")
            require(next(tokens, None) == "=", "invalid replay record assignment")
            value = next(tokens, None)
            require(value is not None and value not in ("}", ",", "="), "missing replay record value")
            if value == "{":
                value = fields()
            elif re.fullmatch(r"-?[0-9]+", value):
                value = int(value)
            result[name] = value
            end = next(tokens, None)
            if end == "}":
                break
            require(end == ",", "invalid separator in replay record")
            name = next(tokens, None)
        return result

    require(next(tokens, None) == "{", "missing replay record")
    result = fields()
    require(next(tokens, None) is None, "unexpected fields following replay record")
    return result


def scalar(value, value_type):
    kind = value_type.representation
    if kind == "bool":
        require(type(value) is int and value in (0, 1), "invalid recorded bool")
        return bool(value)
    if kind == "Bytes":
        require(isinstance(value, list) and all(type(byte) is int and 0 <= byte <= 255 for byte in value),
                "invalid recorded bytes")
        return value
    if isinstance(value, str) and value_type.identity:
        return value  # The trace renderer prints the name of a published enum variant.
    require(type(value) is int, f"invalid recorded {kind}")
    if kind == "u64" and value < 0:
        value += 1 << 64
    if kind in INTEGER_TYPES:
        lower, upper = integer_range(kind)
        require(lower <= value <= upper, f"recorded value outside {kind}")
    return value


def typed(model, value_type, value):
    if not value_type.is_record:
        return scalar(value, value_type)
    fields = model.fields(value_type)
    if isinstance(value, list):
        require(len(fields) == len(value), "replay snapshot does not match the record layout")
        value = {column.name: item for column, item in zip(fields, value, strict=True)}
    require(isinstance(value, dict) and value.keys() == {column.name for column in fields},
            f"replay record does not match {value_type.identity}")
    return {column.name: typed(model, column.value_type, value[column.name]) for column in fields}


def snapshot(model, value_type, encoded):
    return ABSENT if encoded == "absent" else typed(model, value_type, read_json(encoded))


def position(frames, number, boundary):
    require(number >= 0 and boundary >= 0, "negative replay position")
    item = frames.setdefault(number, Frame(number, boundary))
    require(item.boundary == boundary, f"conflicting byte offsets for event {number}")
    return item


def state_record(frame, model, ordinal, row):
    name, kind, *data = row
    require(name in model.transitions, f"unknown recorded transition: {name}")
    if kind == "result":
        require(ordinal not in frame.transitions and len(data) in (2, 4)
                and data[1] in ("committed", "aborted"), "invalid transition result")
        frame.transitions[ordinal] = Transition(name, int(data[0]), data[1])
        return
    transition = frame.transitions.get(ordinal)
    require(transition is not None and transition.name == name, "state record without its transition")
    require(kind in ("state", "before", "delta", "draft") and len(data) >= 5, "invalid state record")
    state, schema, revision, key, version, *data = data
    require(state in model.states, f"unknown recorded state: {state}")
    key_type, value_type = model.states[state]
    key = scalar(int(key), key_type)
    layout = model.records[value_type.identity]
    require((schema, int(revision)) == (layout.get("schema", layout["name"]), layout.get("revision", 0)),
            f"snapshot layout disagrees with compiler model for {state}")
    address = (state, key)
    if kind == "before":
        require(len(data) == 1 and address not in transition.before, "invalid before-state")
        transition.before[address] = Snapshot(snapshot(model, value_type, data[0]), int(version))
    elif kind == "delta":
        require(len(data) == 3 and transition.outcome == "committed" and address in transition.before,
                "invalid committed state change")
        column, old, updated = data
        column_type = model.resolve(value_type, column)
        changes = transition.deltas.setdefault(address, {})
        before = transition.before[address].values
        expected = ABSENT if before is ABSENT else before[column]
        require(column not in changes and expected == snapshot(model, column_type, old), "inconsistent state change")
        changes[column] = snapshot(model, column_type, updated)


def read_capture(completed, model, size, version):
    require(completed.returncode == 0,
            f"{version} returned {completed.returncode}: {completed.stderr.decode(errors='replace')[-1000:]}")
    frames = {}
    diagnostics = []
    for line in completed.stderr.decode(errors="replace").split("\n"):
        line = line.rstrip("\r")
        if not line:
            continue
        tag, *row = line.split("\t")
        require(tag != "AILPROPERTY_CAPTURE_FAILED", f"{version} could not record original property inputs")
        if tag not in ("AILSTATE", "AILOBS", "AILINPUT"):
            diagnostics.append(line)
            continue
        require(len(row) >= 5, "incomplete replay record")
        number, boundary, ordinal = map(int, row[:3])
        frame = position(frames, number, boundary)
        if tag == "AILSTATE":
            state_record(frame, model, ordinal, row[3:])
            continue
        require(len(row) == 6, "invalid replay event")
        schema, revision, data = row[3:]
        revision = int(revision)
        value_type = model.schema_type(schema, revision)
        entry = Record(schema, revision, value_type, typed(model, value_type, named_record(data)))
        if tag == "AILINPUT":
            require(number > 0 and frame.input is None, "duplicate replay input event")
            frame.input = entry
        else:
            frame.observations.append(entry)
    offset = 0
    inputs = 0
    for number, frame in sorted(frames.items()):
        if frame.input:
            inputs += 1
            require(number == inputs and offset < frame.boundary <= size, f"invalid boundary for input {number}")
            offset = frame.boundary
        else:
            require(number == 0 and frame.boundary == 0, f"missing recorded input for event {number}")
    require(offset == size, f"{version} consumed {offset} of {size} bytes of the trace")
    return frames, diagnostics


def read_properties(completed):
    if completed is None:
        return []
    require(completed.returncode == 0, f"original property oracle returned {completed.returncode}: "
            f"{completed.stderr.decode(errors='replace')[-1000:]}")
    properties = []
    for line in completed.stderr.decode().splitlines():
        if line.startswith("StateProperty: "):
            continue  # The compiled property also emits its legacy human-readable diagnostic.
        tag, *row = line.split("\t")
        require(tag == "AILPROPERTY" and len(row) in (6, 7), f"unexpected property oracle output: {line}")
        event, boundary, status, code, unit, transition = row[:6]
        require(status in ("passed", "violated", "unchecked"), "invalid original property verdict")
        require(len(row) == 7 or status == "unchecked", "original property oracle omitted a property name")
        properties.append(Property(int(event), int(boundary), status, int(code),
                                   qualified(unit, transition), row[6] if len(row) == 7 else None))
    return properties

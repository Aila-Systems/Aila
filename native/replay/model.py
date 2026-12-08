"""Types and contracts exported by ailac for replay tools."""

from dataclasses import dataclass
import json


class ReplayError(Exception):
    """The available source or trace evidence is insufficient to check the request."""


def require(condition, message):
    if not condition:
        raise ReplayError(message)


def object_members(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON member: {key}")
        result[key] = value
    return result


def read_json(data):
    def invalid_constant(value):
        raise ReplayError(f"invalid JSON number: {value}")

    return json.loads(data, object_pairs_hook=object_members, parse_constant=invalid_constant)


def qualified(unit, name):
    return f"{unit}::{name}" if unit else name


def from_name(item):
    return qualified(item["unit"], item["name"])


@dataclass(frozen=True)
class ValueType:
    representation: str
    identity: str = ""
    is_record: bool = False

    @classmethod
    def load(cls, row):
        identity = row.get("identity")
        if identity:
            return cls(row["representation"], from_name(identity), identity["kind"] == "record")
        return cls(row["representation"])


@dataclass(frozen=True)
class Field:
    name: str
    value_type: ValueType
    number: int | None


@dataclass(frozen=True)
class Grant:
    transition: str
    operation: str
    state: str
    key: str
    field: str | None = None

    @classmethod
    def load(cls, transition, row):
        return cls(transition, row["operation"], qualified(row["unit"], row["state"]), row["key"], row.get("field"))

    def report(self):
        return {key: value for key, value in vars(self).items() if value is not None}


class Model:
    def __init__(self, data):
        rows = [read_json(line) for line in data.splitlines()]
        require(rows and rows[0] == {"kind": "replay-model", "version": 1},
                "unsupported compiler replay model")
        self.records = {}
        self.states = {}
        self.transitions = {}
        self.schema_types = {}
        self.grants = set()
        self.properties = set()
        for row in rows[1:]:
            name = from_name(row)
            match row["kind"]:
                case "record":
                    require(name not in self.records, f"ambiguous record declaration: {name}")
                    self.records[name] = row
                    if "schema" in row:
                        key = (row["schema"], row["revision"])
                        require(key not in self.schema_types, f"ambiguous published schema: {key}")
                        self.schema_types[key] = name
                case "state":
                    require(name not in self.states, f"ambiguous state declaration: {name}")
                    self.states[name] = (ValueType.load(row["key"]), ValueType.load(row["value"]))
                case "transition":
                    require(name not in self.transitions, f"ambiguous transition declaration: {name}")
                    self.transitions[name] = row
                    self.grants.update(Grant.load(name, right) for right in row["grants"])
                    self.properties.update((name, prop) for prop in row["properties"])
                case other:
                    raise ReplayError(f"unknown replay model record: {other}")

    def fields(self, value_type):
        require(value_type.is_record and value_type.identity in self.records,
                f"expected a known record type: {value_type.identity or value_type.representation}")
        row = self.records[value_type.identity]
        fields = [Field(field["name"], ValueType.load(field["type"]), field.get("number")) for field in row["fields"]]
        return sorted(fields, key=(lambda field: field.number) if "schema" in row else (lambda field: field.name))

    def resolve(self, value_type, path):
        for part in path.split("."):
            field = next((field for field in self.fields(value_type) if field.name == part), None)
            require(field is not None, f"unknown field {part} in {path}")
            value_type = field.value_type
        return value_type

    def event_type(self, transition, schema):
        require(transition in self.transitions, f"unknown transition: {transition}")
        matches = []
        for parameter in self.transitions[transition]["parameters"]:
            value_type = ValueType.load(parameter["type"])
            if value_type.is_record and self.records[value_type.identity].get("schema") == schema:
                matches.append(value_type)
        require(len(matches) == 1, f"{schema} must name one published input parameter of {transition}")
        return matches[0]

    def schema_type(self, name, revision):
        identity = self.schema_types.get((name, revision))
        require(identity is not None, f"unknown schema revision: {name} revision {revision}")
        return ValueType("i64", identity, True)


def literal_value(value, value_type):
    """Check an integer or boolean literal in the type of the other operand."""
    require(not value_type.is_record, "a record cannot be compared to a scalar literal")
    kind = value_type.representation
    if kind == "bool":
        require(type(value) is bool, "expected a bool literal")
        return
    require(kind in INTEGER_TYPES and type(value) is int, f"expected an integer literal of type {kind}")
    lower, upper = integer_range(kind)
    require(lower <= value <= upper, f"literal {value} is outside {kind}")


INTEGER_TYPES = {f"{sign}{width}" for sign in ("i", "u") for width in (8, 16, 32, 64)}


def integer_range(kind):
    width = int(kind[1:])
    if kind[0] == "u":
        return 0, (1 << width) - 1
    return -(1 << (width - 1)), (1 << (width - 1)) - 1

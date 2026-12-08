"""Parse and type-check the versioned edit-intent document."""

from dataclasses import dataclass
from pathlib import Path
import re

from model import INTEGER_TYPES, Grant, ReplayError, literal_value, read_json, require


def members(value, required, optional=()):
    require(isinstance(value, dict), "expected an object in the intent document")
    missing = set(required) - value.keys()
    unexpected = value.keys() - set(required) - set(optional)
    require(not missing, f"missing intent fields: {', '.join(sorted(missing))}")
    require(not unexpected, f"unknown intent fields: {', '.join(sorted(unexpected))}")


def strings(value, label):
    require(isinstance(value, list) and all(isinstance(item, str) for item in value),
            f"{label} must contain strings")
    require(len(value) == len(set(value)), f"duplicate entry in {label}")
    return tuple(value)


def text(value, label):
    require(isinstance(value, str) and value, f"{label} must be a nonempty string")
    return value


def objects(value, label):
    require(isinstance(value, list) and all(isinstance(item, dict) for item in value),
            f"{label} must contain objects")
    return value


def fingerprint(value, label):
    require(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None,
            f"{label} must be a lowercase SHA-256 digest")
    return value


@dataclass(frozen=True)
class Expression:
    kind: str
    value: object
    value_type: object
    state: str = ""
    key: object = None

    def resolve(self, frame, transition):
        if self.kind == "literal":
            return self.value
        if self.kind == "input":
            return lookup(frame.input_value, self.value, "input")
        key = self.key.resolve(frame, transition)
        row = transition.before.get((self.state, key))
        require(row is not None, f"baseline before-state unavailable for {self.state}[{key}]")
        return lookup(row.values, self.value, self.state)


def lookup(value, path, source):
    for part in path.split("."):
        require(isinstance(value, dict) and part in value, f"{source} has no recorded field {path}")
        value = value[part]
    return value


def parse_expression(expression, model, event_type, key_context=False):
    require(isinstance(expression, dict) and len(expression) == 1, "an operand must select input, before or literal")
    if "input" in expression:
        path = text(expression["input"], "input field path")
        return Expression("input", path, model.resolve(event_type, path))
    if "literal" in expression:
        value = expression["literal"]
        require(type(value) in (bool, int), "an equality literal must be an integer or bool")
        return Expression("literal", value, None)
    if "before" in expression and not key_context:
        before = expression["before"]
        members(before, ("state", "key", "field"))
        state = text(before["state"], "state")
        require(state in model.states, f"unknown state: {state}")
        key_type, row_type = model.states[state]
        key = parse_expression(before["key"], model, event_type, key_context=True)
        check_key(key, key_type)
        path = text(before["field"], "before field path")
        return Expression("before", path, model.resolve(row_type, path), state, key)
    raise ReplayError("a key may select input or literal; an equality operand may also select before")


def check_key(expression, value_type):
    require(value_type.representation in INTEGER_TYPES and not value_type.is_record, "expected an integral state key")
    if expression.kind == "literal":
        literal_value(expression.value, value_type)
    else:
        require(expression.value_type == value_type, f"incompatible state key: expected {value_type}")


def equality(condition, model, event_type):
    members(condition, ("equal",))
    operands = condition["equal"]
    require(isinstance(operands, list) and len(operands) == 2, "equal expects two operands")
    left, right = (parse_expression(operand, model, event_type) for operand in operands)
    if left.value_type is None or right.value_type is None:
        typed, literal = (left, right) if left.value_type is not None else (right, left)
        require(typed.value_type is not None, "equality needs a typed input or before field")
        literal_value(literal.value, typed.value_type)
    else:
        require(left.value_type == right.value_type, f"incompatible equality operands: {left.value_type} and {right.value_type}")
    return left, right


@dataclass(frozen=True)
class Change:
    state: str
    key: Expression
    fields: tuple

    def covers(self, frame, transition, state, key, field):
        if state != self.state or not any(field == allowed or field.startswith(f"{allowed}.") for allowed in self.fields):
            return False
        return key == self.key.resolve(frame, transition)


@dataclass(frozen=True)
class Rule:
    transition: str
    schema: str
    condition: tuple
    changes: tuple
    properties: frozenset
    observations: tuple

    def matches(self, frame, transition):
        if self.transition != transition.name or self.schema != frame.input_schema:
            return False
        left, right = self.condition
        return left.resolve(frame, transition) == right.resolve(frame, transition)


@dataclass(frozen=True)
class Intent:
    rules: tuple
    grants: frozenset

    @property
    def properties(self):
        return {(rule.transition, prop) for rule in self.rules for prop in rule.properties}


def parse_change(change, model, event_type):
    members(change, ("state", "key", "fields"))
    name = text(change["state"], "state")
    require(name in model.states, f"unknown state: {name}")
    key_type, row_type = model.states[name]
    key = parse_expression(change["key"], model, event_type, key_context=True)
    check_key(key, key_type)
    fields = strings(change["fields"], "allowed fields")
    require(fields, "an allowed change requires at least one field")
    for field in fields:
        model.resolve(row_type, field)
    return Change(name, key, fields)


def parse_rule(rule, model, revision):
    members(rule, ("transition", "schema", "when"), ("changes", "properties", "observations"))
    transition = text(rule["transition"], "transition")
    schema = text(rule["schema"], "schema")
    event_type = model.event_type(transition, schema)
    changes = tuple(parse_change(item, model, event_type) for item in objects(rule.get("changes", []), "changes"))
    properties = set()
    for item in objects(rule.get("properties", []), "properties"):
        members(item, ("name", "revision"))
        name = text(item["name"], "property")
        require((transition, name) in model.properties, f"unknown original property: {transition}.{name}")
        require(fingerprint(item["revision"], "property revision") == revision, f"property revision mismatch: {name}")
        require(name not in properties, f"duplicate property allowance: {name}")
        properties.add(name)
    observations = []
    for item in objects(rule.get("observations", []), "observations"):
        members(item, ("schema", "revision", "fields"))
        name = text(item["schema"], "observation schema")
        number = item["revision"]
        require(type(number) is int, "observation revision must be an integer")
        value_type = model.schema_type(name, number)
        fields = strings(item["fields"], "observation fields")
        require(fields, "an observation allowance requires at least one field")
        for field in fields:
            model.resolve(value_type, field)
        observations.append((name, number, fields))
    require(changes or properties or observations, f"empty allowance for {transition}")
    return Rule(transition, schema, equality(rule["when"], model, event_type), changes, frozenset(properties), tuple(observations))


def parse_grants(data, model):
    result = set()
    for row in objects(data, "grantAdditions"):
        members(row, ("transition", "operation", "state", "key"), ("field",))
        field = text(row["field"], "grant field") if "field" in row else None
        grant = Grant(text(row["transition"], "transition"), text(row["operation"], "operation"),
                      text(row["state"], "state"), text(row["key"], "key"), field)
        require(grant in model.grants, f"allowed addition does not name a declared candidate right: {grant}")
        require(grant not in result, f"duplicate grant allowance: {grant}")
        result.add(grant)
    return frozenset(result)


def read_intent(path: Path, baseline, candidate, revision):
    try:
        data = read_json(path.read_bytes())
        members(data, ("version", "baseline"), ("rules", "grantAdditions"))
        require(type(data["version"]) is int and data["version"] == 1, "unsupported intent version")
        expected = fingerprint(data["baseline"], "baseline")
        require(expected == revision, f"baseline revision mismatch: expected {expected}, found {revision}")
        rules = tuple(parse_rule(item, baseline, revision) for item in objects(data.get("rules", []), "rules"))
        return Intent(rules, parse_grants(data.get("grantAdditions", []), candidate))
    except (OSError, ValueError, UnicodeError, ReplayError) as error:
        raise ReplayError(f"{path}: {error}") from error

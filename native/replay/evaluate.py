"""Evaluate intent against static rights and all witnessed events."""

from collections import defaultdict, deque
from itertools import zip_longest

from events import ABSENT, read_capture, read_properties
from model import require


def grant_order(grant):
    return grant.transition, grant.operation, grant.state, grant.key, grant.field or ""


def rights(baseline, candidate, intent):
    removed = sorted(baseline.grants - candidate.grants, key=grant_order)
    added = sorted(candidate.grants - baseline.grants, key=grant_order)
    return {
        "added": [{**grant.report(), "covered": grant in intent.grants} for grant in added],
        "removed": [grant.report() for grant in removed],
    }


def declaration_changes(baseline, candidate, intent):
    return [
        {"transition": transition, "name": name, "covered": (transition, name) in intent.properties}
        for transition, name in sorted(baseline.properties - candidate.properties)
    ]


def columns(model, value_type):
    if not value_type.is_record:
        return None
    return {field.number if field.number is not None else field.name: field for field in model.fields(value_type)}


def field_pairs(left_model, left_type, right_model, right_type):
    require(left_type.is_record == right_type.is_record, "record field changed its value type")
    if not left_type.is_record:
        require(left_type == right_type, f"incompatible value types {left_type} and {right_type}")
        return
    left = columns(left_model, left_type)
    right = columns(right_model, right_type)
    left_schema = left_model.records[left_type.identity].get("schema")
    right_schema = right_model.records[right_type.identity].get("schema")
    require(left_schema == right_schema and left.keys() == right.keys(),
            f"incompatible replay schemas {left_type.identity} and {right_type.identity}")
    return ((column, right[number]) for number, column in left.items())


def field_value(value, name):
    return ABSENT if value is ABSENT else value[name]


def leaves(left_model, left_type, right_model, right_type, values, path=""):
    """Match published fields by ID and internal record fields by name."""
    fields = field_pairs(left_model, left_type, right_model, right_type)
    if fields is None:
        yield path, values
        return
    for left, right in fields:
        names = (left.name, right.name)
        parts = tuple(field_value(value, names[index % 2]) for index, value in enumerate(values))
        nested = f"{path}.{left.name}" if path else left.name
        yield from leaves(left_model, left.value_type, right_model, right.value_type, parts, nested)


def shape(left_model, left, right_model, right):
    if left is None or right is None:
        return left is right
    if left.schema != right.schema:
        return False
    return all(a == b for _, (a, b) in leaves(left_model, left.value_type, right_model, right.value_type,
                                               (left.values, right.values)))


def normalized(value):
    return None if value is ABSENT else value


def state_subjects(transitions):
    addresses = {address for transition in transitions for address in transition.before}
    return [{"state": state, "key": key} for state, key in sorted(addresses)]


def difference(frame, kind, before, after, **identity):
    return {"event": frame.number, "prefixBytes": frame.boundary, "kind": kind, "input": frame.input_value,
            "inputSchema": frame.input_schema, "subjects": state_subjects(frame.transitions.values()),
            **identity, "baseline": normalized(before), "candidate": normalized(after)}


def state_differences(frame, baseline, candidate, left_model, right_model):
    for state, key in sorted(baseline.deltas.keys() | candidate.deltas.keys()):
        require((state, key) in baseline.before and (state, key) in candidate.before,
                f"both executions must provide before-state for {state}[{key}] at event {frame.number}")
        require(left_model.states[state][0] == right_model.states[state][0], f"incompatible key type for {state}")
        before_left = baseline.before[state, key].values
        before_right = candidate.before[state, key].values
        left_delta = baseline.deltas.get((state, key), {})
        right_delta = candidate.deltas.get((state, key), {})
        left_type = left_model.states[state][1]
        right_type = right_model.states[state][1]
        for left, right in field_pairs(left_model, left_type, right_model, right_type):
            if left.name not in left_delta and right.name not in right_delta:
                continue
            original = field_value(before_left, left.name)
            edited = field_value(before_right, right.name)
            values = (original, edited, left_delta.get(left.name, original), right_delta.get(right.name, edited))
            if left.value_type.is_record and (values[2] is ABSENT) != (values[3] is ABSENT):
                # Presence itself is observable, including for a record with no fields.
                yield difference(frame, "state", values[2], values[3], transition=baseline.name,
                                 state=state, key=key, field=left.name)
            else:
                for path, (old_left, old_right, new_left, new_right) in leaves(
                        left_model, left.value_type, right_model, right.value_type, values, left.name):
                    if (old_left != new_left or old_right != new_right) and new_left != new_right:
                        yield difference(frame, "state", new_left, new_right, transition=baseline.name,
                                         state=state, key=key, field=path)


def covered_state(intent, frame, transition, item):
    for rule in intent.rules:
        if rule.transition != transition.name or rule.schema != frame.input_schema:
            continue
        if any(change.covers(frame, transition, item["state"], item["key"], item["field"]) for change in rule.changes):
            if rule.matches(frame, transition):
                return True
    return False


def observations(frame, left_model, candidate, right_model, intent):
    def group(records):
        types = defaultdict(list)
        for record in records:
            types[record.schema].append(record)
        return types

    left = group(frame.observations)
    right = group(candidate.observations)
    left_order = [record.schema for record in frame.observations]
    right_order = [record.schema for record in candidate.observations]
    if left_order != right_order and sorted(left_order) == sorted(right_order):
        yield difference(frame, "observation-order", left_order, right_order), False
    for schema in sorted(left.keys() | right.keys()):
        for occurrence, (a, b) in enumerate(zip_longest(left[schema], right[schema]), 1):
            identity = {"schema": schema, "occurrence": occurrence}
            if a is None or b is None:
                yield difference(frame, "observation-count", a.values if a else ABSENT, b.values if b else ABSENT,
                                 **identity), False
                continue
            for path, (old, new) in leaves(left_model, a.value_type, right_model, b.value_type, (a.values, b.values)):
                if old == new:
                    continue
                matching = []
                for rule in intent.rules:
                    if any((name, revision) == (a.schema, a.revision)
                           and any(path == column or path.startswith(f"{column}.") for column in fields)
                           for name, revision, fields in rule.observations):
                        matching.extend(t for t in frame.transitions.values() if rule.matches(frame, t))
                yield difference(frame, "observation", old, new, **identity, field=path), len({id(t) for t in matching}) == 1


def property_rows(results, original, edited, baseline, intent, side="candidate"):
    expected = defaultdict(deque)
    for number, frame in sorted(edited.items()):
        for transition in frame.transitions.values():
            if transition.name not in baseline.transitions:
                continue
            for prop in baseline.transitions[transition.name]["properties"]:
                expected[number, transition.name, prop].append(transition)
    for result in results:
        frame = edited.get(result.event)
        require(frame is not None and frame.boundary == result.boundary, "property oracle reported an unknown event")
        if result.name is None:
            names = baseline.transitions[result.transition]["properties"]
        else:
            names = (result.name,)
        for name in names:
            checked = expected[result.event, result.transition, name]
            require(checked, f"unexpected original property verdict: {result.transition}.{name}")
            changed = checked.popleft()
            peers = [item for item in frame.transitions.values() if item.name == changed.name]
            matching = [] if result.event not in original else [
                transition for transition in original[result.event].transitions.values() if transition.name == changed.name
            ]
            covered = False
            if side == "candidate" and result.status == "violated" and len(peers) == len(matching):
                index = next(i for i, peer in enumerate(peers) if peer is changed)
                covered = any(name in rule.properties and rule.matches(original[result.event], matching[index])
                              for rule in intent.rules)
            yield {"event": result.event, "prefixBytes": result.boundary, "status": result.status, "code": result.code,
                   "transition": result.transition, "name": name, "declaredBy": "baseline",
                   "covered": covered, "version": side, "subjects": state_subjects([changed])}
    require(not any(expected.values()), "original property oracle omitted a verdict")


def check_frames(original, edited, left_model, right_model, intent):
    for number in sorted(original.keys() | edited.keys()):
        left = original.get(number)
        right = edited.get(number)
        if left is None or right is None:
            frame = left or right
            yield difference(frame, "event", left.input_value if left else ABSENT,
                             right.input_value if right else ABSENT), False
            continue
        require(left.boundary == right.boundary, f"trace boundaries disagree at event {number}")
        if not shape(left_model, left.input, right_model, right.input):
            yield difference(left, "input", left.input_value, right.input_value), False
            continue
        for a, b in zip_longest(left.transitions.values(), right.transitions.values()):
            if a is None or b is None or a.name != b.name:
                yield difference(left, "transition", a.name if a else ABSENT, b.name if b else ABSENT), False
                continue
            if (a.status, a.outcome) != (b.status, b.outcome):
                yield difference(left, "outcome", (a.status, a.outcome), (b.status, b.outcome),
                                 transition=a.name), False
            for item in state_differences(left, a, b, left_model, right_model):
                yield item, covered_state(intent, left, a, item)
        yield from observations(left, left_model, right, right_model, intent)


def check_capture(report, capture, baseline, candidate, intent, size):
    left, left_stderr = read_capture(capture.baseline, baseline, size, "baseline")
    right, right_stderr = read_capture(capture.candidate, candidate, size, "candidate")
    results = read_properties(capture.properties)
    report["properties"] = list(property_rows(results, left, right, baseline, intent))
    if capture.baseline_properties is not None:
        original_results = read_properties(capture.baseline_properties)
        report["properties"].extend(property_rows(original_results, left, left, baseline, intent, "baseline"))
    require(not any(item["status"] == "unchecked" for item in report["properties"]),
            "one or more original properties could not be checked")
    matches = {item["event"] for item in report["properties"] if item["covered"]}
    for item, covered in check_frames(left, right, baseline, candidate, intent):
        if covered:
            report["allowedDifferences"].append(item)
            matches.add(item["event"])
        elif report["firstDifference"] is None:
            report["firstDifference"] = item
    report["stdoutChanged"] = capture.baseline.stdout != capture.candidate.stdout
    report["stderrChanged"] = left_stderr != right_stderr
    report["matchedEvents"] = len(matches)
    return tuple(frame.boundary for _, frame in sorted(left.items()) if frame.input)

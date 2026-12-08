"""Compare published outgoing intents by schema and key within each event."""

from collections import defaultdict
from itertools import zip_longest

from events import read_capture
from model import require


SCHEMA_PREFIX = "outbox.intent."


def keyed(batch):
    result = defaultdict(list)
    for record in batch:
        if record.schema.startswith(SCHEMA_PREFIX):
            key = record.values.get("key")
            require(type(key) is int, f"{record.schema} requires an integral intent key")
            result[record.schema, key].append(record.values)
    return result


def changes(before, after):
    left = keyed(before)
    right = keyed(after)
    for schema, key in sorted(left.keys() | right.keys()):
        old = []
        new = list(right[schema, key])
        for value in left[schema, key]:
            if value in new:
                new.remove(value)
            else:
                old.append(value)
        identity = {"schema": schema, "key": str(key)}
        for prior, current in zip_longest(old, new):
            if prior is None:
                yield {**identity, "kind": "extra", "candidate": current}
            elif current is None:
                yield {**identity, "kind": "missing", "baseline": prior}
            else:
                for name in sorted(prior.keys() | current.keys()):
                    if prior.get(name) != current.get(name):
                        yield {**identity, "kind": name, "baseline": prior.get(name), "candidate": current.get(name)}


def compare_intents(compiler, args, folder, report):
    content = args.trace.read_bytes()
    trace = folder / "trace.ailtr"
    trace.write_bytes(content)
    suffix = ".exe" if compiler.target == "x86_64-pc-windows-msvc" else ""
    left, left_model = compiler.observe(args.baseline, trace, folder / ("baseline" + suffix))
    right, right_model = compiler.observe(args.candidate, trace, folder / ("candidate" + suffix))
    size = len(content)
    before, _ = read_capture(left, left_model, size, "baseline")
    after, _ = read_capture(right, right_model, size, "candidate")
    differences = []
    for event in sorted(before.keys() | after.keys()):
        earlier = before.get(event)
        later = after.get(event)
        observed = list(changes(earlier.observations if earlier else (), later.observations if later else ()))
        if not observed:
            continue
        frame = earlier or later
        differences.append({"event": event, "prefixBytes": frame.boundary, "input": frame.input_value,
                            "changes": observed})
    report["intentDifferences"] = differences
    report["firstDifference"] = differences[0] if differences else None
    report["outcome"] = "different" if differences else "same"
    return int(bool(differences))

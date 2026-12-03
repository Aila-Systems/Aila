"""Verify the same task and unavailable debug option on the non-debug targets."""

import json


def check_target_tasks(invoke, compiler, runner, target, source, image):
    source.write_text(
        'function worker() { return 42; }\n'
        'const task = spawn worker();\n'
        'write(join(task));\n'
    )
    for flags in ((), ("--release",)):
        invoke(compiler, source, "-o", image, "--target", target, *flags)
        if runner:
            result = invoke(runner, image)
            assert result.stdout == b"*" and not result.stderr, result

    original = image.read_bytes()
    debug_map = source.with_suffix(".json")
    rejected = invoke(compiler, source, "-o", image, "--target", target, "--debug-map", debug_map,
                      "--diagnostics=json", status=2)
    assert not rejected.stdout and json.loads(rejected.stderr)["code"] == "TARGET006", rejected
    assert image.read_bytes() == original and not debug_map.exists()

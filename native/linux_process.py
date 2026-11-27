"""Shared process runtime fixture for Linux backends."""


def check_linux_process(invoke, compiler, runner, target, root, source, image):
    source.write_text("""\
import { byteAt, byteLength, bytesFromCells } from "std/bytes";
import { processAddArgument, processCapture, processExitStatus, processInit,
    processSpawnGroup, processStopGroup, processWait, processWaitFor } from "std/process";

const command = 10000;
function add(context, text: Bytes) {
    let index = 0;
    while (index < byteLength(text)) {
        memory[60000 + index] = byteAt(text, index);
        index = index + 1;
    }
    if (processAddArgument(context, 60000, index) !== 0) { fail(); }
}

if (processInit(command) !== 0) { fail(); }
add(command, Bytes("/bin/sh"));
add(command, Bytes("-c"));
add(command, Bytes("printf '%s' \\"$1\\"; exit 7"));
add(command, Bytes("sh"));
add(command, Bytes("раз два"));
const output = 70000;
const count = processCapture(command, output, 4096);
if (count !== 13 || processExitStatus(command) !== 7
    || bytesFromCells(output, count) !== Bytes("раз два")) { fail(); }

if (processInit(command) !== 0) { fail(); }
add(command, Bytes("/bin/sh"));
add(command, Bytes("-c"));
add(command, Bytes("exec /usr/bin/sleep 60"));
const child = processSpawnGroup(command, -1);
if (child <= 0) { fail(); }
const waiting = processWaitFor(child, 10);
const stopped = processStopGroup(child);
const ended = processWait(child);
if (waiting !== -110 || stopped < 0 || ended !== 137) { fail(); }
""")
    for profile in ("debug", "release"):
        flags = ("--release",) if profile == "release" else ()
        invoke(compiler, source, "-o", image, "--target", target, *flags)
        if runner:
            completed = invoke(runner, image)
            assert not completed.stdout and not completed.stderr, completed
        print(f"{target} {profile} process API BUILT {'RUN PASS' if runner else 'RUN BLOCKED (no runner)'}")

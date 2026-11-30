"""Compare complete native artifacts before and after asm emission changes."""

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
TARGETS = (
    "x86_64-unknown-linux-gnu",
    "x86_64-pc-windows-msvc",
    "aarch64-unknown-linux-gnu",
    "riscv64-unknown-linux-gnu",
    "aarch64-apple-darwin",
)
SOURCES = (
    "examples/script/hello.aila",
    "native/system.aila",
    "tests/native/try.aila",
    "tests/native/floats.aila",
    "tests/native/owned-bytes.aila",
    "tests/native/release-arena-loops.aila",
    "tests/native/release-call-frames.aila",
    "tests/native/release-take-inline.aila",
    "tests/native/release-append-loops.aila",
    "tests/native/robustness-repeat-event.aila",
)


def compiled(compiler, flags, source, output):
    output.unlink(missing_ok=True)
    result = subprocess.run(
        [compiler, *flags, ROOT / source, "-o", output],
        cwd=ROOT, capture_output=True, timeout=100, check=False,
    )
    if result.returncode or not output.is_file():
        raise RuntimeError(f"{compiler} {source}: {result.stderr.decode(errors='replace')}")
    return output.read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/native/ailac")
    args = parser.parse_args()
    baseline, candidate = args.baseline.resolve(), args.compiler.resolve()
    with TemporaryDirectory(prefix="aila-asm-parity-") as directory:
        work = Path(directory)
        for target in TARGETS:
            flags = ("--target", target)
            if target.endswith("darwin"):
                flags += ("--emit-object",)
            for profile in ("debug", "release"):
                profile_flags = () if profile == "debug" else ("--release",)
                for source in SOURCES:
                    before = compiled(baseline, flags + profile_flags, source, work / "baseline")
                    after = compiled(candidate, flags + profile_flags, source, work / "candidate")
                    if before != after:
                        offset = next((index for index, pair in enumerate(zip(before, after)) if pair[0] != pair[1]),
                                      min(len(before), len(after)))
                        raise SystemExit(f"{target} {profile} {source}: artifacts differ at byte {offset}")
                print(f"{target} {profile}: {len(SOURCES)} artifacts identical", flush=True)


if __name__ == "__main__":
    main()

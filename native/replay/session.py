"""A compiler session and prepared replay pair. Each replay starts new processes."""

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from model import Model, ReplayError, require


WINDOWS = "x86_64-pc-windows-msvc"


@dataclass(frozen=True)
class Program:
    source: Path
    digest: str
    model: Model


@dataclass(frozen=True)
class Capture:
    baseline: subprocess.CompletedProcess
    candidate: subprocess.CompletedProcess
    properties: subprocess.CompletedProcess | None
    baseline_properties: subprocess.CompletedProcess | None = None


class Compiler:
    def __init__(self, path, target=None, runner=None, release=False):
        self.path = os.fspath(path)
        self.target = target
        self.runner = os.fspath(runner.resolve()) if runner else None
        self.release = release

    def call(self, *args, release=False):
        command = [self.path, *args]
        if self.target:
            command.extend(("--target", self.target))
        if release and self.release:
            command.append("--release")
        result = subprocess.run(command, capture_output=True, check=False)
        require(not result.returncode, result.stderr.decode(errors="replace").strip()
                or f"compiler returned {result.returncode}")
        return result.stdout

    def revision(self, source):
        data = self.call("source", "dependencies", source)
        require(data.endswith(b"\0"), "compiler did not return a source dependency graph")
        paths = data[:-1].split(b"\0")
        digest = sha256(b"aila source graph\0")
        for path in paths:
            data = Path(os.fsdecode(path)).read_bytes()
            # Dependency traversal order and delimiters bind the ordered graph
            # while allowing the checkout and SDK to be moved.
            digest.update(len(data).to_bytes(8, "little"))
            digest.update(data)
        return digest.hexdigest()

    def inspect(self, source):
        source = source.resolve(strict=True)
        digest = self.revision(source)
        model = Model(self.call("--replay-model", source))
        require(self.revision(source) == digest, f"source changed while inspecting {source}")
        return Program(source, digest, model)

    def verify_runner(self):
        if self.runner:
            require(os.access(self.runner, os.X_OK) and Path(self.runner).is_file(),
                    f"TARGET004 configured runner is unavailable {self.runner}")
        elif self.target:
            self.call("--require-target", "runner")

    def execute(self, image, stdin):
        command = [image] if not self.runner else [self.runner, image]
        with stdin.open("rb") as stream:
            return subprocess.run(command, stdin=stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  check=False)

    def observe(self, source, trace, output):
        program = self.inspect(source)
        self.call("--transition-report", "--replay-data", program.source, "-o", output, release=True)
        result = self.execute(output, trace)
        require(result.returncode == 0,
                f"replay returned {result.returncode}: {result.stderr.decode(errors='replace')[-1000:]}")
        return result, program.model


class ReplayPair:
    def __init__(self, compiler, baseline, candidate, capture_baseline=False):
        self.compiler = compiler
        self.baseline = baseline
        self.candidate = candidate
        self.directory = None
        self.left = None
        self.right = None
        self.oracle = None
        self.property_input = None
        self.baseline_input = None
        self.capture_baseline = capture_baseline

    def instrument(self, program, output, property_input=None):
        flags = ["--transition-report"] if property_input is None else ["--property-input", "--property-output", property_input]
        self.compiler.call(*flags, "--replay-data", program.source, "-o", output, release=True)

    def __enter__(self):
        self.compiler.verify_runner()
        self.directory = TemporaryDirectory(prefix="aila-replay-")
        folder = Path(self.directory.name).resolve()
        suffix = ".exe" if self.compiler.target == WINDOWS else ""
        self.left = folder / ("baseline" + suffix)
        self.right = folder / ("candidate" + suffix)
        try:
            if self.baseline.model.properties:
                self.oracle = folder / ("property-oracle" + suffix)
                self.property_input = folder / "property-input"
                if self.capture_baseline:
                    self.baseline_input = folder / "baseline-input"
                self.compiler.call("--property-oracle", "--replay-data", self.baseline.source, "-o", self.oracle, release=True)
            self.instrument(self.baseline, self.left, self.baseline_input)
            self.instrument(self.candidate, self.right, self.property_input)
            for program in (self.baseline, self.candidate):
                require(self.compiler.revision(program.source) == program.digest,
                        f"source changed while preparing {program.source}")
        except BaseException:
            self.directory.cleanup()
            raise
        return self

    def __exit__(self, *exc):
        self.directory.cleanup()

    def run(self, image, trace, property_input):
        if property_input is None:
            return self.compiler.execute(image, trace), None
        # The capture stream is append-only. Every attempted trace starts with
        # an empty file, including traces with no transition invocations.
        property_input.write_bytes(b"")
        completed = self.compiler.execute(image, trace)
        return completed, self.compiler.execute(self.oracle, property_input)

    def replay(self, trace):
        left, original = self.run(self.left, trace, self.baseline_input)
        right, edited = self.run(self.right, trace, self.property_input)
        return Capture(left, right, edited, original)

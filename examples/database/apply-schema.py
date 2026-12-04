#!/usr/bin/env python3
"""Apply the demonstration schema in manifest order."""
import subprocess
import sys
import tomllib
from pathlib import Path


def main():
    driver, binary, *connection = sys.argv[1:]
    schema = Path(__file__).resolve().with_name("schema")
    with (schema / "manifest.toml").open("rb") as stream:
        manifest = tomllib.load(stream)
    dialect = schema / manifest["dialects"][driver]
    for statement in manifest["statements"]:
        path = dialect / statement
        with path.open("rb") as sql:
            subprocess.run([binary, *connection], stdin=sql, check=True)
    print(f"Applied demonstration schema {manifest['version']}")


if __name__ == "__main__":
    main()

"""Fail when a Linux shared library needs a newer glibc than the supported floor."""

import argparse
import re
import subprocess
import sys
from pathlib import Path

NEEDED_SECTION = "Version needs section"
GLIBC_NAME = re.compile(r"Name:\s*GLIBC_(\d+)\.(\d+)(?:\.\d+)*\b")


def required_versions(readelf_output: str) -> list[tuple[int, int]]:
    """GLIBC_<major>.<minor> names from the `.gnu.version_r` section, in order."""
    versions = []
    in_needs = False
    for line in readelf_output.splitlines():
        if line and not line[0].isspace():
            in_needs = line.startswith(NEEDED_SECTION)
        elif in_needs and (match := GLIBC_NAME.search(line)):
            versions.append((int(match[1]), int(match[2])))
    return versions


def check(paths: list[Path], floor: tuple[int, int], run=subprocess.run) -> list[str]:
    problems = []
    for path in paths:
        result = run(
            ["readelf", "--version-info", "--wide", str(path)],
            capture_output=True,
            text=True,
            check=True,
        )
        versions = required_versions(result.stdout)
        if versions and max(versions) > floor:
            highest = max(versions)
            problems.append(
                f"{path}: requires GLIBC_{highest[0]}.{highest[1]} "
                f"(floor GLIBC_{floor[0]}.{floor[1]})"
            )
    return problems


def parse_floor(text: str) -> tuple[int, int]:
    major, minor = text.split(".")
    return int(major), int(minor)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--floor", required=True, type=parse_floor, metavar="MAJOR.MINOR")
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE")
    args = parser.parse_args(argv)

    problems = check(args.files, args.floor, run=subprocess.run)
    if problems:
        print("\n".join(problems))
        return 1
    print(
        f"glibc floor GLIBC_{args.floor[0]}.{args.floor[1]} "
        f"respected by {len(args.files)} libraries"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

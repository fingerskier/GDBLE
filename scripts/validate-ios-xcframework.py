"""Validate libgdble.ios.xcframework: layout, slice metadata, plists, install names, minimum OS and embedded build info."""

import argparse
import plistlib
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artifact_provenance import embedded_info  # noqa: E402

INSTALL_NAME = "@rpath/libgdble.framework/libgdble"
# slice identifier -> (rust target, framework platform, is simulator)
SLICES = {
    "ios-arm64": ("aarch64-apple-ios", "iPhoneOS", False),
    "ios-arm64-simulator": ("aarch64-apple-ios-sim", "iPhoneSimulator", True),
}
# Every slice's AvailableLibraries entry; Xcode selects the slice and its framework from these.
LIBRARY = {"LibraryPath": "libgdble.framework", "SupportedArchitectures": ["arm64"], "SupportedPlatform": "ios"}


class SystemTools:
    def install_name(self, binary: Path) -> str:
        output = subprocess.run(["otool", "-D", str(binary)], check=True, capture_output=True, text=True).stdout
        lines = [line.strip() for line in output.splitlines()[1:] if line.strip()]
        return lines[0] if lines else ""

    def minos_of(self, binary: Path) -> str:
        output = subprocess.run(["vtool", "-show-build", str(binary)], check=True, capture_output=True, text=True).stdout
        match = re.search(r"^\s*minos\s+(\S+)", output, re.MULTILINE)
        return match.group(1) if match else ""


def load_plist(path: Path, problems: list[str]) -> dict | None:
    try:
        return plistlib.loads(path.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError) as error:
        problems.append(f"{path}: unreadable plist ({error})")
        return None


def validate_slice(root: Path, name: str, version: str, expected_min_os: str, tools, problems: list[str]) -> None:
    target, platform, _ = SLICES[name]
    framework = root / name / "libgdble.framework"
    binary = framework / "libgdble"
    plist_path = framework / "Info.plist"
    if not binary.is_file():
        problems.append(f"{name}: missing libgdble binary")
        return

    plist = load_plist(plist_path, problems) if plist_path.is_file() else None
    if plist is None:
        if not plist_path.is_file():
            problems.append(f"{name}: missing framework Info.plist")
    else:
        expected = {
            "CFBundleExecutable": "libgdble",
            "CFBundleIdentifier": "org.gdble.ios",
            "CFBundleName": "libgdble",
            "CFBundlePackageType": "FMWK",
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
            "CFBundleSupportedPlatforms": [platform],
            "MinimumOSVersion": expected_min_os,
        }
        for key, value in expected.items():
            if plist.get(key) != value:
                problems.append(f"{name}: {key} is {plist.get(key)!r}, expected {value!r}")

    installed = tools.install_name(binary)
    if installed != INSTALL_NAME:
        problems.append(f"{name}: install name {installed!r}, expected {INSTALL_NAME!r}")
    minos = tools.minos_of(binary)
    if minos != expected_min_os:
        problems.append(f"{name}: minos {minos}, expected {expected_min_os}")
    if plist is not None and plist.get("MinimumOSVersion") != minos:
        problems.append(f"{name}: minos {minos} differs from plist MinimumOSVersion {plist.get('MinimumOSVersion')!r}")

    try:
        info = embedded_info(binary.read_bytes())
    except ValueError as error:
        problems.append(f"{name}: embedded build info marker: {error}")
        return
    if info.get("target") != target:
        problems.append(f"{name}: marker target {info.get('target')!r}, expected {target!r}")
    if info.get("test_harness") is not False:
        problems.append(f"{name}: marker test_harness must be false")


def validate(xcframework: Path, version: str, min_os: str = "13.0", sim_min_os: str = "14.0", tools=SystemTools()) -> list[str]:
    problems: list[str] = []
    root_plist_path = xcframework / "Info.plist"
    allowed = {root_plist_path}
    root_plist = load_plist(root_plist_path, problems) if root_plist_path.is_file() else None
    if root_plist is None:
        if not root_plist_path.is_file():
            problems.append("xcframework Info.plist is missing")
        return problems

    libraries = {library.get("LibraryIdentifier"): library for library in root_plist.get("AvailableLibraries", [])}
    if len(root_plist.get("AvailableLibraries", [])) != len(libraries) or set(libraries) != set(SLICES):
        problems.append(f"xcframework libraries are {sorted(map(str, libraries))}, expected {sorted(SLICES)}")
    simulator = libraries.get("ios-arm64-simulator")
    if simulator is not None and simulator.get("SupportedPlatformVariant") != "simulator":
        problems.append("ios-arm64-simulator: SupportedPlatformVariant must be simulator")
    device = libraries.get("ios-arm64")
    if device is not None and device.get("SupportedPlatformVariant") is not None:
        problems.append("ios-arm64: SupportedPlatformVariant must be absent")

    for name, (_, _, is_simulator) in SLICES.items():
        if name not in libraries:
            continue
        for key, value in LIBRARY.items():
            if libraries[name].get(key) != value:
                problems.append(f"{name}: {key} is {libraries[name].get(key)!r}, expected {value!r}")
        framework = xcframework / name / "libgdble.framework"
        allowed.update({framework / "libgdble", framework / "Info.plist"})
        validate_slice(xcframework, name, version, sim_min_os if is_simulator else min_os, tools, problems)

    for path in sorted(xcframework.rglob("*")):
        if path.is_file() and path not in allowed:
            problems.append(f"unexpected file {path.relative_to(xcframework)}")
    return problems


def cargo_version(root: Path) -> str:
    match = re.search(r'^version\s*=\s*"([^"]+)"', (root / "Cargo.toml").read_text(encoding="utf-8"), re.MULTILINE)
    if not match:
        raise ValueError("Cargo.toml has no version")
    return match.group(1)


def main(argv: list[str] | None = None, tools=None) -> int:
    repo = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xcframework", nargs="?", type=Path, default=repo / "addons" / "gdble" / "libgdble.ios.xcframework")
    parser.add_argument("--version", help="expected version (default: Cargo.toml)")
    parser.add_argument("--min-os", default="13.0")
    parser.add_argument("--sim-min-os", default="14.0")
    args = parser.parse_args(argv)
    try:
        problems = validate(args.xcframework, args.version or cargo_version(repo), args.min_os, args.sim_min_os,
                            tools or SystemTools())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        problems = [str(error)]
    if problems:
        for problem in problems:
            print(f"iOS xcframework validation failed: {problem}", file=sys.stderr)
        return 1
    print("iOS xcframework valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())

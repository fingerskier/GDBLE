"""Export a throwaway project and count NSBluetoothAlwaysUsageDescription in its Info.plist.

An iOS export must contain the key exactly once, whether GDBLE injects it or the preset
already has it (--preset-key). A macOS export (--platform macos) must not contain it.
--build then compiles the exported Xcode project for the device, unsigned, and checks that
the app embeds libgdble.framework and its executable loads it. That proves
libgdble.ios.xcframework links into Godot's iOS template. --build-sim does the same for the
arm64 simulator. That needs a custom export template: the simulator libgodot in Godot's
official iOS templates is x86_64-only, so no arm64 simulator app links against it.
Runs on macOS only; elsewhere it prints "skipped: not macOS" and exits 0.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

KEY = "NSBluetoothAlwaysUsageDescription"
PRESET_DESCRIPTION = "Provided by the export preset."
# The iOS exporter refuses to run without a team ID, even for project-only exports.
# Nothing is signed, so a dummy value is enough.
TEAM_ID = "ABCDE12345"
BUNDLE_ID = "org.gdble.exporttest"
DEVICE_SDK, SIMULATOR_SDK = "iphoneos", "iphonesimulator"
EMBEDDED_FRAMEWORK = "Frameworks/libgdble.framework/libgdble"
LINKED_FRAMEWORK = "@rpath/libgdble.framework/libgdble"
# Godot 4.2's iOS exporter derives the app icons from the project icon and fails without one.
PROJECT = """config_version=5

[application]

config/name="GDBLE export test"
config/icon="res://icon.svg"

[rendering]

textures/vram_compression/import_etc2_astc=true
"""
ICON = '<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128"><rect width="128" height="128" fill="#478cbf"/></svg>\n'


def find_plists(out: Path, platform_name: str) -> list[Path]:
    """The exported app's Info.plist; framework plists inside the export are not the app's."""
    if platform_name == "macos":
        return sorted(out.glob("*.app/Contents/Info.plist"))
    return sorted(out.glob("**/*-Info.plist"))


def usage_values(path: Path) -> list[str]:
    """The values of the plist's top-level NSBluetoothAlwaysUsageDescription keys.

    Read as XML elements, because plistlib keeps only one of two duplicate keys. As on iOS, only
    a <key> child of the top-level <dict> whose text is exactly the key counts: whitespace makes
    another key, and keys in nested dictionaries or comments are not the app's.
    """
    top = ET.parse(path).getroot().find("dict")
    entries = [] if top is None else list(top)
    return [(entries[index + 1].text or "") if index + 1 < len(entries) else ""
            for index, entry in enumerate(entries) if entry.tag == "key" and entry.text == KEY]


def count_key(plists: list[Path]) -> int:
    return sum(len(usage_values(path)) for path in plists)


def cfg_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value) if isinstance(value, str) else str(value)


def export_presets(platform_name: str, preset_key: bool) -> str:
    if platform_name == "macos":
        name = "macOS"
        options = {
            "export/distribution_type": 0,  # Testing: allows a plain .app.
            "application/bundle_identifier": BUNDLE_ID,
            "codesign/codesign": 0,
            "notarization/notarization": 0,
        }
    else:
        name = "iOS"
        options = {
            "application/app_store_team_id": TEAM_ID,
            "application/bundle_identifier": BUNDLE_ID,
            "application/export_project_only": True,
        }
        if preset_key:
            options["application/additional_plist_content"] = f"<key>{KEY}</key><string>{PRESET_DESCRIPTION}</string>"
    preset = {"name": name, "platform": name, "runnable": True, "export_filter": "all_resources",
              "include_filter": "", "exclude_filter": "", "export_path": ""}
    lines = ["[preset.0]", ""] + [f"{key}={cfg_value(value)}" for key, value in preset.items()]
    lines += ["", "[preset.0.options]", ""] + [f"{key}={cfg_value(value)}" for key, value in options.items()]
    return "\n".join(lines) + "\n"


def resolve_executable(requested: str) -> str:
    path = Path(requested).expanduser()
    located = str(path.resolve()) if path.is_file() else shutil.which(requested)
    if not located:
        raise SystemExit(f"Godot executable not found: {requested!r}")
    return located


def run_logged(command: list[str], timeout: int, **kwargs) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as error:
        raise SystemExit(f"Timed out after {timeout}s: {' '.join(command)}") from error


def run_godot(godot: str, project: Path, arguments: list[str]) -> None:
    command = [godot, "--headless", "--path", str(project), *arguments]
    result = run_logged(command, 600, env={**os.environ, "GODOT_SILENCE_ROOT_WARNING": "1"})
    output = result.stdout + result.stderr
    # A Rust panic inside an editor callback is caught by Godot, so the exit code alone misses it.
    if result.returncode or "panic" in output.lower():
        print(output, end="")
        raise SystemExit(f"Godot failed (exit {result.returncode}): {' '.join(arguments)}")


def build(out: Path, sdks: list[str], derived_data: Path) -> bool:
    projects = sorted(out.glob("*.xcodeproj"))
    if len(projects) != 1:
        print(f"expected one .xcodeproj in {out}, found {len(projects)}")
        return False
    project = projects[0]
    succeeded = True
    for sdk in sdks:
        # -derivedDataPath, which xcodebuild accepts only with -scheme, gives the app a fixed path
        # and keeps the build out of ~/Library/Developer/Xcode/DerivedData.
        command = ["xcodebuild", "-project", str(project), "-scheme", project.stem, "-configuration", "Debug",
                   "-sdk", sdk, "-derivedDataPath", str(derived_data), "ARCHS=arm64", "CODE_SIGNING_ALLOWED=NO", "build"]
        result = run_logged(command, 1800, cwd=out)
        tail = (result.stdout + result.stderr).strip().splitlines()[-15:]
        passed = result.returncode == 0 and "** BUILD SUCCEEDED **" in result.stdout
        print(f"{sdk}: " + ("BUILD SUCCEEDED" if passed else "BUILD FAILED"))
        if not passed:
            print("\n".join(tail))
        else:
            passed = links_gdble(derived_data / "Build/Products" / f"Debug-{sdk}" / f"{project.stem}.app")
        succeeded &= passed
    return succeeded


def links_gdble(app: Path) -> bool:
    """A project without GDBLE also builds, so check the app embeds libgdble and loads it."""
    if not (app / EMBEDDED_FRAMEWORK).is_file():
        print(f"missing: {app.name}/{EMBEDDED_FRAMEWORK}")
        return False
    print(f"embedded: {app.name}/{EMBEDDED_FRAMEWORK}")
    executable = app / app.stem
    if LINKED_FRAMEWORK not in run_logged(["otool", "-L", str(executable)], 60).stdout:
        print(f"not linked: {app.name}/{executable.name} does not load {LINKED_FRAMEWORK}")
        return False
    print(f"linked: {app.name}/{executable.name} loads {LINKED_FRAMEWORK}")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--godot", required=True, help="Godot editor executable")
    parser.add_argument("--addon", required=True, type=Path, help="addons/gdble directory to test")
    parser.add_argument("--platform", choices=["ios", "macos"], default="ios")
    parser.add_argument("--preset-key", action="store_true", help="put the usage key in the preset's additional plist content")
    parser.add_argument("--build", action="store_true",
                        help="compile the exported Xcode project for the device (iphoneos), unsigned, and check the app embeds and loads libgdble")
    parser.add_argument("--build-sim", action="store_true",
                        help="the same for the arm64 simulator (needs a custom template with an arm64 simulator libgodot)")
    args = parser.parse_args(argv)
    # Validated before the macOS-only skip, so a bad combination fails on every OS.
    sdks = ([DEVICE_SDK] if args.build else []) + ([SIMULATOR_SDK] if args.build_sim else [])
    if args.platform == "macos" and (args.preset_key or sdks):
        parser.error("--preset-key, --build and --build-sim apply to iOS exports only")
    if platform.system() != "Darwin":
        print("skipped: not macOS")
        return 0
    godot = resolve_executable(args.godot)
    if not (args.addon / "gdble.gdextension").is_file():
        raise SystemExit(f"Not an addon directory: {args.addon}")

    with tempfile.TemporaryDirectory(prefix="gdble-export-") as temporary:
        project, out = Path(temporary) / "project", Path(temporary) / "out"
        shutil.copytree(args.addon, project / "addons/gdble")
        out.mkdir()
        (project / "project.godot").write_text(PROJECT, encoding="utf-8")
        (project / "icon.svg").write_text(ICON, encoding="utf-8")
        (project / "export_presets.cfg").write_text(export_presets(args.platform, args.preset_key), encoding="utf-8")
        # No import pass: the export waits for the first scan, which loads the extension.
        preset, target = ("macOS", out / "test.app") if args.platform == "macos" else ("iOS", out / "test.ipa")
        run_godot(godot, project, ["--export-debug", preset, str(target)])

        plists = find_plists(out, args.platform)
        if not plists:
            print(f"no exported Info.plist found under {out}")
            return 1
        try:
            for path in plists:
                print(f"plist: {path.relative_to(out).as_posix()}")
                for value in usage_values(path):
                    print(f"value: {value}")
            count = count_key(plists)
        except ET.ParseError as error:
            print(f"unparsable plist: {error}")
            return 1
        print(f"count={count}")
        if count != (0 if args.platform == "macos" else 1):
            return 1
        if sdks and not build(out, sdks, Path(temporary) / "DerivedData"):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

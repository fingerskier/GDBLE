import contextlib
import importlib.util
import io
import json
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
SPEC = importlib.util.spec_from_file_location(
    "validate_ios_xcframework", Path(__file__).with_name("validate-ios-xcframework.py"))
validator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validator)

VERSION = "0.6.0"
SLICES = {
    "ios-arm64": ("aarch64-apple-ios", "iPhoneOS", "13.0"),
    "ios-arm64-simulator": ("aarch64-apple-ios-sim", "iPhoneSimulator", "14.0"),
}
INSTALL_NAME = "@rpath/libgdble.framework/libgdble"


class FakeTools:
    """Reports install name and minos keyed by the slice directory name."""

    def __init__(self, minos=None, install_name=INSTALL_NAME):
        self.minos = minos or {name: values[2] for name, values in SLICES.items()}
        self.install = install_name

    def _slice(self, binary):
        return Path(binary).parent.parent.name

    def install_name(self, binary):
        return self.install

    def minos_of(self, binary):
        return self.minos[self._slice(binary)]


def marker(target, test_harness=False):
    info = {"version": VERSION, "target": target, "test_harness": test_harness}
    return b"\x00junk\x00GDBLE_BUILD_INFO_V1:" + json.dumps(info).encode() + b"\x00tail"


class ValidateIosXcframeworkTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "libgdble.ios.xcframework"
        libraries = []
        for name, (target, platform, minos) in SLICES.items():
            framework = self.root / name / "libgdble.framework"
            framework.mkdir(parents=True)
            (framework / "libgdble").write_bytes(marker(target))
            with (framework / "Info.plist").open("wb") as handle:
                plistlib.dump(self.framework_plist(platform, minos), handle)
            library = {
                "LibraryIdentifier": name,
                "LibraryPath": "libgdble.framework",
                "SupportedArchitectures": ["arm64"],
                "SupportedPlatform": "ios",
            }
            if name.endswith("simulator"):
                library["SupportedPlatformVariant"] = "simulator"
            libraries.append(library)
        self.write_root_plist(libraries)

    def framework_plist(self, platform, minos):
        return {
            "CFBundleExecutable": "libgdble",
            "CFBundleIdentifier": "org.gdble.ios",
            "CFBundleName": "libgdble",
            "CFBundlePackageType": "FMWK",
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "CFBundleSupportedPlatforms": [platform],
            "MinimumOSVersion": minos,
        }

    def write_root_plist(self, libraries):
        with (self.root / "Info.plist").open("wb") as handle:
            plistlib.dump({
                "AvailableLibraries": libraries,
                "CFBundlePackageType": "XFWK",
                "XCFrameworkFormatVersion": "1.0",
            }, handle)

    def edit_library(self, slice_name, **changes):
        """Change the slice's AvailableLibraries entry; None removes the key."""
        libraries = plistlib.loads((self.root / "Info.plist").read_bytes())["AvailableLibraries"]
        library = next(library for library in libraries if library["LibraryIdentifier"] == slice_name)
        for key, value in changes.items():
            if value is None:
                library.pop(key, None)
            else:
                library[key] = value
        self.write_root_plist(libraries)

    def edit_framework_plist(self, slice_name, **changes):
        path = self.root / slice_name / "libgdble.framework" / "Info.plist"
        data = plistlib.loads(path.read_bytes())
        data.update(changes)
        path.write_bytes(plistlib.dumps(data))

    def run_validate(self, tools=None):
        return validator.validate(self.root, VERSION, tools=tools or FakeTools())

    def assertFails(self, problems, text):
        self.assertTrue(any(text in problem for problem in problems), problems)

    def test_valid_bundle(self):
        self.assertEqual(self.run_validate(), [])

    def test_wrong_library_metadata_fails(self):
        # Xcode picks the slice, and the framework inside it, from this metadata.
        original = (self.root / "Info.plist").read_bytes()
        corruptions = (("LibraryPath", "missing.framework"), ("LibraryPath", None),
                       ("SupportedArchitectures", ["x86_64"]), ("SupportedArchitectures", ["arm64", "x86_64"]),
                       ("SupportedPlatform", "macos"), ("SupportedPlatform", None))
        for slice_name in SLICES:
            for key, value in corruptions:
                with self.subTest(slice=slice_name, key=key, value=value):
                    self.edit_library(slice_name, **{key: value})
                    self.assertFails(self.run_validate(), f"{slice_name}: {key}")
                    (self.root / "Info.plist").write_bytes(original)

    def test_platform_variant_marks_only_the_simulator(self):
        original = (self.root / "Info.plist").read_bytes()
        for slice_name, variant in (("ios-arm64-simulator", None), ("ios-arm64-simulator", "maccatalyst"),
                                    ("ios-arm64", "simulator")):
            with self.subTest(slice=slice_name, variant=variant):
                self.edit_library(slice_name, SupportedPlatformVariant=variant)
                self.assertFails(self.run_validate(), f"{slice_name}: SupportedPlatformVariant")
                (self.root / "Info.plist").write_bytes(original)

    def test_missing_simulator_slice_fails(self):
        libraries = plistlib.loads((self.root / "Info.plist").read_bytes())["AvailableLibraries"]
        self.write_root_plist(libraries[:1])
        self.assertFails(self.run_validate(), "ios-arm64-simulator")

    def test_wrong_executable_key_fails(self):
        self.edit_framework_plist("ios-arm64", CFBundleExecutable="gdble")
        self.assertFails(self.run_validate(), "CFBundleExecutable")

    def test_minos_mismatch_fails(self):
        tools = FakeTools(minos={"ios-arm64": "12.0", "ios-arm64-simulator": "14.0"})
        self.assertFails(self.run_validate(tools), "minos")

    def test_simulator_slice_at_14_passes_but_device_at_14_fails(self):
        self.assertEqual(self.run_validate(), [])
        self.edit_framework_plist("ios-arm64", MinimumOSVersion="14.0")
        tools = FakeTools(minos={"ios-arm64": "14.0", "ios-arm64-simulator": "14.0"})
        problems = self.run_validate(tools)
        self.assertFails(problems, "ios-arm64: minos 14.0")
        self.assertFalse(any("ios-arm64-simulator" in problem for problem in problems), problems)

    def test_plist_minimum_os_must_match_binary(self):
        self.edit_framework_plist("ios-arm64-simulator", MinimumOSVersion="13.0")
        self.assertFails(self.run_validate(), "MinimumOSVersion")

    def test_wrong_install_name_fails(self):
        self.assertFails(self.run_validate(FakeTools(install_name="libgdble.dylib")), "install name")

    def test_wrong_target_marker_fails(self):
        binary = self.root / "ios-arm64-simulator/libgdble.framework/libgdble"
        binary.write_bytes(marker("aarch64-apple-ios"))
        self.assertFails(self.run_validate(), "target")

    def test_test_harness_marker_fails(self):
        binary = self.root / "ios-arm64/libgdble.framework/libgdble"
        binary.write_bytes(marker("aarch64-apple-ios", test_harness=True))
        self.assertFails(self.run_validate(), "test_harness")

    def test_missing_or_duplicate_marker_fails(self):
        binary = self.root / "ios-arm64/libgdble.framework/libgdble"
        binary.write_bytes(b"no marker")
        self.assertFails(self.run_validate(), "marker")
        binary.write_bytes(marker("aarch64-apple-ios") * 2)
        self.assertFails(self.run_validate(), "marker")

    def test_extra_file_fails(self):
        (self.root / "ios-arm64/libgdble.framework/extra.txt").write_text("x")
        self.assertFails(self.run_validate(), "extra.txt")

    def test_main_reports_valid_and_invalid(self):
        argv = [str(self.root), "--version", VERSION]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(validator.main(argv, tools=FakeTools()), 0)
            (self.root / "stray").write_text("x")
            self.assertEqual(validator.main(argv, tools=FakeTools()), 1)
        self.assertIn("iOS xcframework valid", out.getvalue())
        self.assertIn("stray", err.getvalue())


if __name__ == "__main__":
    unittest.main()

import contextlib
import importlib.util
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("ios_export", Path(__file__).with_name("test-ios-export.py"))
harness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(harness)

HEADER = ('<?xml version="1.0" encoding="UTF-8"?>\n'
          '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
          '<plist version="1.0">\n<dict>\n')
USAGE = "<key>NSBluetoothAlwaysUsageDescription</key>\n<string>Talks to nearby devices.</string>\n"


def plist(body: str) -> str:
    return HEADER + "<key>CFBundleExecutable</key>\n<string>test</string>\n" + body + "</dict>\n</plist>\n"


class IosExportHarnessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.out = Path(temporary.name)

    def write(self, relative: str, text: str) -> Path:
        path = self.out / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_counts_key_once(self):
        path = self.write("test/test-Info.plist", plist(USAGE + "<key>Other</key>\n<string>NSBluetoothAlwaysUsageDescription</string>\n"))
        self.assertEqual(harness.count_key([path]), 1)

    def test_counts_duplicates(self):
        # plistlib would keep only the last duplicate key, so the count must come from the raw XML.
        path = self.write("test/test-Info.plist", plist(USAGE + "\t<key> NSBluetoothAlwaysUsageDescription </key><string>Again.</string>\n"))
        self.assertEqual(harness.count_key([path]), 2)

    def test_finds_plist_in_nested_project(self):
        expected = self.write("test/test-Info.plist", plist(USAGE))
        self.write("test.xcodeproj/project.pbxproj", "// !$*UTF8*$!\n")
        # Framework plists inside the exported project must not be mistaken for the app's.
        self.write("test/dylibs/addons/gdble/libgdble.ios.xcframework/ios-arm64/libgdble.framework/Info.plist", plist(USAGE))
        self.write("test/dylibs/addons/gdble/libgdble.ios.xcframework/Info.plist", plist(""))
        self.assertEqual(harness.find_plists(self.out, "ios"), [expected])
        self.assertEqual(harness.count_key(harness.find_plists(self.out, "ios")), 1)

    def test_finds_macos_app_plist(self):
        expected = self.write("test.app/Contents/Info.plist", plist(""))
        self.write("test.app/Contents/Frameworks/libgdble.framework/Resources/Info.plist", plist(USAGE))
        self.assertEqual(harness.find_plists(self.out, "macos"), [expected])
        self.assertEqual(harness.count_key([expected]), 0)

    def test_skips_off_macos(self):
        output = io.StringIO()
        with patch.object(harness.platform, "system", return_value="Linux"), contextlib.redirect_stdout(output):
            self.assertEqual(harness.main(["--godot", "godot", "--addon", "addon"]), 0)
        self.assertEqual(output.getvalue().strip(), "skipped: not macOS")

    def test_build_gates_on_the_device_and_build_sim_adds_the_simulator(self):
        addon = self.write("addon/gdble.gdextension", "").parent

        def export(godot, project, arguments):
            out = Path(arguments[-1]).parent
            (out / "test").mkdir()
            (out / "test/test-Info.plist").write_text(plist(USAGE), encoding="utf-8")
            (out / "test.xcodeproj").mkdir()

        for flags, expected in ((["--build"], ["iphoneos"]), (["--build-sim"], ["iphonesimulator"]),
                                (["--build", "--build-sim"], ["iphoneos", "iphonesimulator"])):
            built = []

            def xcodebuild(command, timeout, **kwargs):
                self.assertIn("ARCHS=arm64", command)
                built.append(command[command.index("-sdk") + 1])
                return subprocess.CompletedProcess(command, 0, "** BUILD SUCCEEDED **\n", "")

            with patch.object(harness.platform, "system", return_value="Darwin"), \
                    patch.object(harness, "resolve_executable", side_effect=lambda requested: requested), \
                    patch.object(harness, "run_godot", side_effect=export), \
                    patch.object(harness, "run_logged", side_effect=xcodebuild), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(harness.main(["--godot", "godot", "--addon", str(addon), *flags]), 0)
            self.assertEqual(built, expected, flags)

    def test_build_flags_apply_to_ios_only(self):
        with patch.object(harness.platform, "system", return_value="Darwin"), contextlib.redirect_stderr(io.StringIO()):
            for flag in ("--build", "--build-sim", "--preset-key"):
                with self.assertRaises(SystemExit, msg=flag):
                    harness.main(["--godot", "godot", "--addon", "addon", "--platform", "macos", flag])


if __name__ == "__main__":
    unittest.main()

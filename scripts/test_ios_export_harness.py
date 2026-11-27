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
        # plistlib would keep only the last duplicate key, so the count must come from the XML elements.
        path = self.write("test/test-Info.plist", plist(USAGE + "\t<key>NSBluetoothAlwaysUsageDescription</key><string>Again.</string>\n"))
        self.assertEqual(harness.count_key([path]), 2)
        self.assertEqual(harness.usage_values(path), ["Talks to nearby devices.", "Again."])

    def test_counts_only_exact_top_level_keys(self):
        # As on iOS: whitespace makes another key, and nested or commented-out keys are not the app's.
        for body in ("<key> NSBluetoothAlwaysUsageDescription </key><string>x</string>\n",
                     "<key>Outer</key><dict><key>NSBluetoothAlwaysUsageDescription</key><string>x</string></dict>\n",
                     "<key>List</key><array><dict><key>NSBluetoothAlwaysUsageDescription</key><string>x</string></dict></array>\n",
                     "<!-- <key>NSBluetoothAlwaysUsageDescription</key><string>x</string> -->\n",
                     "<key>Note</key><string>NSBluetoothAlwaysUsageDescription</string>\n",
                     "<key>NSBluetoothAlwaysUsageDescriptionOld</key><string>x</string>\n"):
            with self.subTest(body=body):
                self.assertEqual(harness.count_key([self.write("test/test-Info.plist", plist(body))]), 0)
        path = self.write("test/test-Info.plist", plist("<key>Outer</key><dict><key>A</key><string>a</string></dict>\n" + USAGE))
        self.assertEqual(harness.count_key([path]), 1)

    def test_fails_on_an_unparsable_plist(self):
        code, _, output = self.run_build([], info_plist=plist(USAGE).replace("</dict>", ""))
        self.assertEqual(code, 1, output)
        self.assertIn("unparsable plist", output)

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

    def run_build(self, flags, returncode=0, stdout="** BUILD SUCCEEDED **\n", embed=True, loads="@rpath/libgdble.framework/libgdble",
                  info_plist=plist(USAGE)):
        """main() with a faked Godot export, xcodebuild and otool. Returns (exit code, SDKs built, output)."""
        addon = self.write("addon/gdble.gdextension", "").parent
        built = []

        def export(godot, project, arguments):
            out = Path(arguments[-1]).parent
            (out / "test").mkdir()
            (out / "test/test-Info.plist").write_text(info_plist, encoding="utf-8")
            (out / "test.xcodeproj").mkdir()

        def run_logged(command, timeout, **kwargs):
            if command[0] == "otool":
                return subprocess.CompletedProcess(command, 0, f"{command[-1]}:\n\t{loads} (compatibility version 0.0.0)\n", "")
            self.assertEqual(command[0], "xcodebuild")
            self.assertIn("ARCHS=arm64", command)
            sdk = command[command.index("-sdk") + 1]
            built.append(sdk)
            app = Path(command[command.index("-derivedDataPath") + 1]) / f"Build/Products/Debug-{sdk}/test.app"
            app.mkdir(parents=True)
            (app / "test").write_bytes(b"app")
            if embed:
                (app / "Frameworks/libgdble.framework").mkdir(parents=True)
                (app / "Frameworks/libgdble.framework/libgdble").write_bytes(b"library")
            return subprocess.CompletedProcess(command, returncode, stdout, "")

        output = io.StringIO()
        with patch.object(harness.platform, "system", return_value="Darwin"), \
                patch.object(harness, "resolve_executable", side_effect=lambda requested: requested), \
                patch.object(harness, "run_godot", side_effect=export), \
                patch.object(harness, "run_logged", side_effect=run_logged), \
                contextlib.redirect_stdout(output):
            code = harness.main(["--godot", "godot", "--addon", str(addon), *flags])
        return code, built, output.getvalue()

    def test_build_gates_on_the_device_and_build_sim_adds_the_simulator(self):
        for flags, expected in ((["--build"], ["iphoneos"]), (["--build-sim"], ["iphonesimulator"]),
                                (["--build", "--build-sim"], ["iphoneos", "iphonesimulator"])):
            code, built, output = self.run_build(flags)
            self.assertEqual((code, built), (0, expected), output)
            self.assertEqual(output.count("loads @rpath/libgdble.framework/libgdble"), len(expected), output)

    def test_build_fails_when_xcodebuild_exits_non_zero(self):
        code, _, output = self.run_build(["--build"], returncode=65)
        self.assertEqual(code, 1, output)

    def test_build_fails_without_build_succeeded(self):
        code, _, output = self.run_build(["--build"], stdout="Build log without the success line.\n")
        self.assertEqual(code, 1, output)

    def test_build_fails_when_the_app_does_not_embed_gdble(self):
        # BUILD SUCCEEDED also holds for a project without GDBLE.
        code, _, output = self.run_build(["--build"], embed=False)
        self.assertEqual(code, 1, output)

    def test_build_fails_when_the_app_does_not_load_gdble(self):
        code, _, output = self.run_build(["--build"], loads="@rpath/libother.framework/libother")
        self.assertEqual(code, 1, output)

    def test_build_flags_apply_to_ios_only(self):
        # Checked before the macOS-only skip, so the rule holds on every OS.
        for system in ("Linux", "Darwin"):
            for flag in ("--build", "--build-sim", "--preset-key"):
                errors = io.StringIO()
                with patch.object(harness.platform, "system", return_value=system), \
                        contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                    harness.main(["--godot", "godot", "--addon", "addon", "--platform", "macos", flag])
                self.assertEqual(raised.exception.code, 2, (system, flag))
                self.assertIn("apply to iOS exports only", errors.getvalue(), (system, flag))


if __name__ == "__main__":
    unittest.main()

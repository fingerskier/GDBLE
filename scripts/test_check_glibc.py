import importlib.util
import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


spec = importlib.util.spec_from_file_location(
    "check_glibc", Path(__file__).with_name("check-glibc.py")
)
check_glibc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_glibc)


def readelf_output(needed=(), defined=()):
    """Canned `readelf --version-info --wide` text for a shared library."""
    lines = [
        "Version symbols section '.gnu.version' contains 3 entries:",
        " Addr: 0x0000000000000a10  Offset: 0x000a10  Link: 5 (.dynsym)",
        "  000:   0 (*local*)       2 (GLIBC_2.99)       1 (*global*)",
        "",
    ]
    if defined:
        lines += [
            "Version definition section '.gnu.version_d' contains 2 entries:",
            "  Addr: 0x0000000000000a30  Offset: 0x000a30  Link: 6 (.dynstr)",
            "  000000: Rev: 1  Flags: BASE   Index: 1  Cnt: 1  Name: libgdble.so",
        ]
        lines += [
            f"  0x001c: Rev: 1  Flags: none  Index: {i + 2}  Cnt: 1  Name: {name}"
            for i, name in enumerate(defined)
        ]
        lines.append("")
    if needed:
        lines += [
            "Version needs section '.gnu.version_r' contains 2 entries:",
            " Addr: 0x0000000000000a60  Offset: 0x000a60  Link: 6 (.dynstr)",
            "  000000: Version: 1  File: libc.so.6  Cnt: %d" % len(needed),
        ]
        lines += [
            f"  0x{0x10 * (i + 1):04x}:   Name: {name}  Flags: none  Version: {5 - i}"
            for i, name in enumerate(needed)
        ]
        lines.append("")
    return "\n".join(lines) + "\n"


def fake_run(outputs):
    calls = []
    kwargs_seen = []

    def run(command, **kwargs):
        calls.append(command)
        kwargs_seen.append(kwargs)
        return SimpleNamespace(stdout=outputs[Path(command[-1])], returncode=0)

    run.calls = calls
    run.kwargs = kwargs_seen
    return run


class CheckGlibcTests(unittest.TestCase):
    def test_parses_versions(self):
        text = readelf_output(["GLIBC_2.17", "GLIBC_2.34", "GLIBC_2.3.4", "GLIBC_PRIVATE"])
        self.assertEqual(
            check_glibc.required_versions(text), [(2, 17), (2, 34), (2, 3)]
        )

    def test_ignores_glibc_names_outside_version_r(self):
        text = readelf_output(needed=["GLIBC_2.17"], defined=["GLIBC_2.40"])
        self.assertEqual(check_glibc.required_versions(text), [(2, 17)])

    def test_at_floor_passes(self):
        lib = Path("libgdble.linux.arm64.so")
        run = fake_run({lib: readelf_output(["GLIBC_2.17", "GLIBC_2.34"])})
        self.assertEqual(check_glibc.check([lib], (2, 34), run=run), [])
        self.assertEqual(
            run.calls, [["readelf", "--version-info", "--wide", str(lib)]]
        )

    def test_readelf_runs_in_the_c_locale(self):
        lib = Path("libgdble.so")
        run = fake_run({lib: readelf_output(["GLIBC_2.34"])})
        check_glibc.check([lib], (2, 34), run=run)
        self.assertEqual(run.kwargs[0]["env"]["LC_ALL"], "C")
        self.assertIn("PATH", run.kwargs[0]["env"])

    def test_scan_reports_highest_requirement_or_none(self):
        needy = Path("libneedy.so")
        static = Path("libstatic.so")
        run = fake_run(
            {
                needy: readelf_output(["GLIBC_2.17", "GLIBC_2.34", "GLIBC_2.3.4"]),
                static: readelf_output(),
            }
        )
        self.assertEqual(
            check_glibc.scan([needy, static], run=run),
            [(needy, (2, 34)), (static, None)],
        )

    def test_newer_symbol_fails_with_symbol_named(self):
        lib = Path("libgdble.linux.arm64.so")
        run = fake_run({lib: readelf_output(["GLIBC_2.17", "GLIBC_2.35"])})
        problems = check_glibc.check([lib], (2, 34), run=run)
        self.assertEqual(
            problems,
            ["libgdble.linux.arm64.so: requires GLIBC_2.35 (floor GLIBC_2.34)"],
        )

    def test_no_glibc_symbols_passes(self):
        lib = Path("libstatic.so")
        run = fake_run({lib: readelf_output()})
        self.assertEqual(check_glibc.check([lib], (2, 34), run=run), [])

    def test_main_reports_measured_requirement_per_library(self):
        arm = Path("libgdble.linux.arm64.so")
        x86 = Path("libgdble.linux.x86_64.so")
        run = fake_run(
            {
                arm: readelf_output(["GLIBC_2.17", "GLIBC_2.34"]),
                x86: readelf_output(["GLIBC_2.28"]),
            }
        )
        out = io.StringIO()
        with mock.patch.object(check_glibc.subprocess, "run", run), redirect_stdout(out):
            self.assertEqual(
                check_glibc.main(["--floor", "2.34", str(arm), str(x86)]), 0
            )
        self.assertEqual(
            out.getvalue().splitlines(),
            [
                "libgdble.linux.arm64.so: highest GLIBC_2.34",
                "libgdble.linux.x86_64.so: highest GLIBC_2.28",
                "glibc floor GLIBC_2.34 respected by 2 libraries",
            ],
        )

    def test_main_reports_when_no_requirements_found(self):
        lib = Path("libgdble.so")
        run = fake_run({lib: readelf_output()})
        out = io.StringIO()
        with mock.patch.object(check_glibc.subprocess, "run", run), redirect_stdout(out):
            self.assertEqual(check_glibc.main(["--floor", "2.34", str(lib)]), 0)
        self.assertEqual(
            out.getvalue().splitlines(),
            [
                "libgdble.so: no GLIBC version requirements found",
                "glibc floor GLIBC_2.34 respected by 1 library",
            ],
        )

    def test_main_failure_keeps_failure_line_format(self):
        lib = Path("libgdble.so")
        run = fake_run({lib: readelf_output(["GLIBC_2.36"])})
        out = io.StringIO()
        with mock.patch.object(check_glibc.subprocess, "run", run), redirect_stdout(out):
            self.assertEqual(check_glibc.main(["--floor", "2.34", str(lib)]), 1)
        self.assertIn(
            "libgdble.so: requires GLIBC_2.36 (floor GLIBC_2.34)",
            out.getvalue().splitlines(),
        )


if __name__ == "__main__":
    unittest.main()

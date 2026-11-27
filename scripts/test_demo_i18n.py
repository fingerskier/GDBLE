"""Check that every Chinese UI literal in the demo debugger has an English translation."""
from collections import Counter
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent.parent
DEBUGGER = ROOT / "demo/debugger"
CJK = re.compile("[　-〿一-鿿＀-￯]")
LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
TRANSLATED = re.compile(r"\btr\(|TranslationServer\.translate\(")
CONSTANT = re.compile(r"^\s*const\s+(\w+)\b")
ENTRY = re.compile(r'^\s*"((?:[^"\\]|\\.)*)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,?\s*$')
PLACEHOLDER = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[sdfxXoc]")


def sources() -> list[Path]:
    return sorted(path for path in DEBUGGER.glob("*.gd") if path.name != "i18n.gd")


def cjk_lines() -> list[tuple[Path, int, str]]:
    found = []
    for path in sources():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if any(CJK.search(literal) for literal in LITERAL.findall(line)):
                found.append((path, number, line))
    return found


def literals() -> set[str]:
    return {literal for _, _, line in cjk_lines() for literal in LITERAL.findall(line) if CJK.search(literal)}


def english() -> dict[str, str]:
    path = DEBUGGER / "i18n.gd"
    if not path.is_file():
        return {}
    return {m.group(1): m.group(2) for m in map(ENTRY.match, path.read_text(encoding="utf-8").splitlines()) if m}


def placeholders(text: str) -> Counter:
    return Counter(PLACEHOLDER.findall(text.replace("%%", "")))


class DemoI18nTests(unittest.TestCase):
    def test_every_cjk_literal_is_translated(self):
        consumers = [line for path in sources() for line in path.read_text(encoding="utf-8").splitlines() if TRANSLATED.search(line)]
        missing = []
        for path, number, line in cjk_lines():
            constant = CONSTANT.match(line)
            if constant:
                pattern = re.compile(r"(?:\btr|TranslationServer\.translate)\(.*\b" + constant.group(1) + r"\b")
                if not any(pattern.search(consumer) for consumer in consumers):
                    missing.append(f"{path.name}:{number}: constant {constant.group(1)} is never translated")
            elif not TRANSLATED.search(line):
                missing.append(f"{path.name}:{number}: {line.strip()}")
        self.assertEqual([], missing, f"{len(missing)} untranslated line(s)")

    def test_every_literal_has_english(self):
        table = english()
        self.assertTrue(table, "demo/debugger/i18n.gd has no EN entries")
        self.assertEqual([], sorted(literals() - table.keys()))

    def test_english_has_no_cjk(self):
        self.assertEqual([], [key for key, value in english().items() if CJK.search(value)])

    def test_placeholders_match(self):
        self.assertEqual([], [key for key, value in english().items() if placeholders(key) != placeholders(value)])

    def test_title_is_pinned(self):
        self.assertEqual("GDBLE Debugger", english().get("GDBLE 调试工具"))


if __name__ == "__main__":
    unittest.main()

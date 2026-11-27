"""Check that every Chinese UI literal in the demo debugger has an English translation."""
from collections import Counter
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent.parent
DEBUGGER = ROOT / "demo/debugger"
CJK = re.compile("[　-〿一-鿿＀-￯]")
LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
CALL = re.compile(r"(?<![\w.])(?:tr|TranslationServer\.translate)\(")
OPENING = re.compile(r"(?<![\w.])(?:tr|TranslationServer\.translate)\(\s*$")
CLOSING = re.compile(r'^\s*(?:\)|,\s*"(\w+)"\s*\))')
CONSTANT = re.compile(r"^\s*const\s+(\w+)\b")
ENTRY = re.compile(r'^\s*"((?:[^"\\]|\\.)*)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,?\s*$')
CONTEXT = re.compile(r'^\s*"(\w+)"\s*:\s*\{\s*$')
PLACEHOLDER = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[sdfxXoc]")


def sources() -> list[Path]:
    return sorted(path for path in DEBUGGER.glob("*.gd") if path.name != "i18n.gd")


def has_cjk(text: str) -> bool:
    return any(CJK.search(literal) for literal in LITERAL.findall(text))


def skip_string(text: str, index: int) -> int:
    """Return the index just past the string literal that starts at text[index]."""
    index += 1
    while index < len(text) and text[index] != '"':
        index += 2 if text[index] == "\\" else 1
    return index + 1


def translation_calls(text: str) -> list[str]:
    """First argument of every tr()/TranslationServer.translate() call, using balanced parentheses."""
    calls = []
    index = 0
    while index < len(text):
        if text[index] == '"':
            index = skip_string(text, index)
            continue
        match = CALL.match(text, index)
        if not match:
            index += 1
            continue
        depth, cursor, first_end = 1, match.end(), None
        while cursor < len(text) and depth:
            char = text[cursor]
            if char == '"':
                cursor = skip_string(text, cursor)
                continue
            if char in "([{":
                depth += 1
            elif char in ")]}":
                depth -= 1
            elif char == "," and depth == 1 and first_end is None:
                first_end = cursor
            cursor += 1
        calls.append(text[match.end():(first_end if first_end is not None else cursor - 1)])
        index = match.end()
    return calls


def untranslated_literals(text: str, name: str = "source") -> list[str]:
    """CJK literals on non-const lines that are not themselves the first argument of a translation call."""
    problems = []
    for number, line in enumerate(text.splitlines(), 1):
        if CONSTANT.match(line):
            continue
        for match in LITERAL.finditer(line):
            if CJK.search(match.group(1)) and not (OPENING.search(line[:match.start()]) and CLOSING.match(line[match.end():])):
                problems.append(f"{name}:{number}: {match.group(0)} in: {line.strip()}")
    return problems


def unconsumed_constants(texts: list[str]) -> list[str]:
    """Constants with CJK literals whose name is not inside the first argument of a translation call."""
    arguments = [argument for text in texts for argument in translation_calls(text)]
    names = [m.group(1) for text in texts for line in text.splitlines() if (m := CONSTANT.match(line)) and has_cjk(line)]
    return [name for name in names if not any(re.search(r"\b" + name + r"\b", argument) for argument in arguments)]


def contexts_used(text: str) -> set[tuple[str, str]]:
    return {(m.group(2), m.group(1)) for m in re.finditer(r'\btr\("((?:[^"\\\n]|\\.)*)",\s*"(\w+)"\)', text)}


def literals() -> set[str]:
    return {literal for path in sources() for line in path.read_text(encoding="utf-8").splitlines() for literal in LITERAL.findall(line) if CJK.search(literal)}


def english() -> dict[tuple[str, str], str]:
    """Entries of i18n.gd keyed by (context, source); the context is "" for EN."""
    path = DEBUGGER / "i18n.gd"
    if not path.is_file():
        return {}
    table, context, nested = {}, "", False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("const EN_CONTEXT"):
            nested = True
        elif nested and (m := CONTEXT.match(line)):
            context = m.group(1)
        elif (m := ENTRY.match(line)):
            table[(context if nested else "", m.group(1))] = m.group(2)
    return table


def placeholders(text: str) -> Counter:
    return Counter(PLACEHOLDER.findall(text.replace("%%", "")))


class DemoI18nTests(unittest.TestCase):
    def test_every_cjk_literal_is_translated(self):
        texts = [path.read_text(encoding="utf-8") for path in sources()]
        missing = [problem for path, text in zip(sources(), texts) for problem in untranslated_literals(text, path.name)]
        missing += [f"constant {name} is never translated" for name in unconsumed_constants(texts)]
        self.assertEqual([], missing, f"{len(missing)} untranslated item(s)")

    def test_every_literal_has_english(self):
        table = english()
        self.assertTrue(table, "demo/debugger/i18n.gd has no EN entries")
        base = {key for context, key in table if context == ""}
        self.assertEqual([], sorted(literals() - base))
        used = {pair for path in sources() for pair in contexts_used(path.read_text(encoding="utf-8"))}
        self.assertEqual([], sorted(pair for pair in used if pair not in table))
        self.assertEqual([], sorted(key for context, key in table if context and key not in base))

    def test_english_has_no_cjk(self):
        self.assertEqual([], [key for key, value in english().items() if CJK.search(value)])

    def test_placeholders_match(self):
        self.assertEqual([], [key for key, value in english().items() if placeholders(key[1]) != placeholders(value)])

    def test_title_is_pinned(self):
        self.assertEqual("GDBLE Debugger", english().get(("", "GDBLE 调试工具")))

    def test_contexts_are_defined(self):
        table = english()
        self.assertEqual("Scan started", table.get(("log", "开始扫描")))
        self.assertEqual("Sent", table.get(("log", "发送")))
        self.assertEqual("Notify", table.get(("flag", "通知")))


class CheckerFixtureTests(unittest.TestCase):
    """The checker itself must reject partial wrappers and accept correct forms."""

    OPERATION = 'const OPERATION_LABELS := {"read": "读取"}\n'

    def test_unwrapped_ternary_branch_fails(self):
        self.assertEqual(1, len(untranslated_literals('x = tr("A") if x else "开始扫描"\n')))
        self.assertEqual(1, len(untranslated_literals('x = tr("停止扫描") if x else "开始扫描"\n')))

    def test_mixed_line_fails(self):
        self.assertEqual(1, len(untranslated_literals('_log(tr("%s失败：%s%s") % [a, b, "；请重新订阅"])\n')))

    def test_literal_in_wrong_argument_position_fails(self):
        self.assertEqual(1, len(untranslated_literals('x = tr(prefix, "开始扫描")\n')))
        self.assertEqual(1, len(untranslated_literals('x = tr("A" + "开始扫描")\n')))

    def test_constant_without_translation_call_fails(self):
        body = 'var x := OPERATION_LABELS.get(op)\nvar y := tr("Other")\n_log(tr("Other") + OPERATION_LABELS.get(op))\n'
        self.assertEqual(["OPERATION_LABELS"], unconsumed_constants([self.OPERATION + body]))

    def test_constant_outside_first_argument_fails(self):
        body = 'var x := tr("Other", OPERATION_LABELS.get(op))\n'
        self.assertEqual(["OPERATION_LABELS"], unconsumed_constants([self.OPERATION + body]))

    def test_correct_forms_pass(self):
        good = [
            'x = tr("停止扫描") if x else tr("开始扫描")',
            'x = tr("%s失败：%s%s") % [a, b, tr("；请重新订阅")]',
            'x = tr("通知", "flag")',
            'x = {"read": tr("读"), "notify": tr("通知", "flag")}[p]',
            'x = TranslationServer.translate("%d 字节") % [n]',
            'x = tr("服务  ") + str(u)',
        ]
        for line in good:
            self.assertEqual([], untranslated_literals(line + "\n"), line)
        for body in ['_log(tr(OPERATION_LABELS.get(op, op)))', 'x = tr(OPERATION_LABELS[op])']:
            self.assertEqual([], unconsumed_constants([self.OPERATION + body + "\n"]), body)


if __name__ == "__main__":
    unittest.main()

"""Check that every Chinese UI literal in the demo debugger has an English translation.

Every read of a constant that holds Chinese text (CONST, CONST.get(...) or CONST[...]) must be the
entire first argument of tr(), self.tr() or TranslationServer.translate(): translate the constant's
value first, then concatenate or format. A qualified read (self.NAME, Controller.NAME, a.b.NAME) is
a read too, in any scanned file, and is checked as a whole.

Known limitations, none of them implemented:
- redundant grouping, tr(("...")), fails loudly;
- a backslash-newline continuation fails loudly;
- aliasing is not followed: a constant copied into a variable or passed to a helper
  (var labels := OPERATION_LABELS) is not seen;
- dynamic or reflective access (get("OPERATION_LABELS"), get_script().get_script_constant_map())
  is invisible;
- a project-specific wrapper that calls tr() internally is not recognised as a translation call.
The checker is a lint, not a GDScript parser, and code review remains the backstop.
"""
from collections import Counter
from pathlib import Path
import re
from typing import NamedTuple
import unittest

ROOT = Path(__file__).resolve().parent.parent
DEBUGGER = ROOT / "demo/debugger"
CJK = re.compile("[　-〿一-鿿＀-￯]")
# A call of tr(), self.tr() or TranslationServer.translate() that is not part of a longer name.
CALL = re.compile(r"(?<![\w.])(?:self\.tr|tr|TranslationServer\.translate)\s*\(")
CONSTANT = re.compile(r"(?m)^[ \t]*const[ \t]+(\w+)")
PLACEHOLDER = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[sdfxXoc]")
# Escapes other than \uXXXX and \UXXXXXX. A backslash before a newline continues the string; any
# other escaped character, such as a quote or a backslash, stands for itself.
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "\n": ""}


class Literal(NamedTuple):
    start: int  # offset of the opening quote, or of its r, & or ^ prefix
    end: int  # offset just past the closing quote
    value: str  # the string the literal stands for


def read_string(text: str, index: int, raw: bool) -> tuple[int, str]:
    """Return (end, value) of the string literal whose opening quote is text[index]."""
    quote = text[index] * 3 if text.startswith(text[index] * 3, index) else text[index]
    cursor, value = index + len(quote), []
    while not text.startswith(quote, cursor):
        if cursor >= len(text) or (len(quote) == 1 and text[cursor] == "\n"):
            raise ValueError(f"unterminated string on line {text.count(chr(10), 0, index) + 1}")
        escaped = text[cursor + 1] if text[cursor] == "\\" and cursor + 1 < len(text) else None
        if escaped is None:
            value.append(text[cursor])
            cursor += 1
        elif raw:
            # A raw string keeps every backslash; one still stops the next quote or backslash from ending it.
            pair = escaped in (quote[0], "\\")
            value.append(text[cursor:cursor + 2] if pair else "\\")
            cursor += 2 if pair else 1
        elif escaped in "uU":
            digits = 4 if escaped == "u" else 6
            value.append(chr(int(text[cursor + 2:cursor + 2 + digits], 16)))
            cursor += 2 + digits
        else:
            value.append(ESCAPES.get(escaped, escaped))
            cursor += 2
    return cursor + len(quote), "".join(value)


def scan(text: str) -> tuple[str, list[Literal]]:
    """Split GDScript source into code and string literals, in every form Godot 4.2 accepts:
    "…", '…', triple-quoted, raw (r"…") and StringName or NodePath (&"…", ^"…").

    The code is the text with every comment and literal blanked to spaces, newlines kept, so a
    search in it finds executable code only, at the text's own offsets.
    """
    code, literals, index = list(text), [], 0
    while index < len(text):
        if text[index] == "#":
            newline = text.find("\n", index)
            start, end = index, len(text) if newline < 0 else newline
        elif text[index] in "'\"":
            before = text[index - 2:index - 1] if index > 1 else ""
            prefix = text[index - 1] if index and text[index - 1] in "r&^" else ""
            if prefix == "r" and (before.isalnum() or before == "_"):
                prefix = ""  # the end of a name, not a raw-string prefix
            start = index - len(prefix)
            end, value = read_string(text, index, prefix == "r")
            literals.append(Literal(start, end, value))
        else:
            index += 1
            continue
        code[start:end] = [" " if char != "\n" else char for char in text[start:end]]
        index = end
    return "".join(code), literals


def translation_arguments(code: str) -> list[tuple[int, int]]:
    """Offsets (start, end) of the first argument of every translation call in scanned code."""
    spans = []
    for call in CALL.finditer(code):
        depth, cursor, first_end = 1, call.end(), None
        while cursor < len(code) and depth:
            if code[cursor] in "([{":
                depth += 1
            elif code[cursor] in ")]}":
                depth -= 1
            elif code[cursor] == "," and depth == 1 and first_end is None:
                first_end = cursor
            cursor += 1
        spans.append((call.end(), cursor - 1 if first_end is None else first_end))
    return spans


def constants(code: str) -> list[tuple[str, int, int]]:
    """(name, start, end) of every const declaration in scanned code, to the end of its statement."""
    found = []
    for declaration in CONSTANT.finditer(code):
        depth, cursor = 0, declaration.end()
        while cursor < len(code):
            char = code[cursor]
            if depth <= 0 and (char == ";" or (char == "\n" and code[cursor - 1] != "\\")):
                break
            depth += (char in "([{") - (char in ")]}")
            cursor += 1
        found.append((declaration.group(1), declaration.start(), cursor))
    return found


def untranslated_literals(text: str, name: str = "source") -> list[str]:
    """CJK literals outside const declarations that are not, alone, the first argument of a
    translation call. A constant is translated where it is used instead: see unconsumed_constants."""
    code, literals = scan(text)
    declared = [(start, end) for _, start, end in constants(code)]
    arguments = translation_arguments(code)
    lines, problems = text.splitlines(), []
    for literal in literals:
        if not CJK.search(literal.value) or any(start <= literal.start < end for start, end in declared):
            continue
        if not any(start <= literal.start and literal.end <= end and not code[start:end].strip() for start, end in arguments):
            number = text.count("\n", 0, literal.start) + 1
            problems.append(f"{name}:{number}: {text[literal.start:literal.end]} in: {lines[number - 1].strip()}")
    return problems


def balanced_end(code: str, cursor: int) -> int:
    """Offset just past the bracket that closes the one opened at code[cursor - 1]."""
    depth = 1
    while cursor < len(code) and depth:
        depth += (code[cursor] in "([{") - (code[cursor] in ")]}")
        cursor += 1
    return cursor


READ_SUFFIX = re.compile(r"\s*(?:\.get\s*\(|\[)")


def constant_read_end(code: str, end: int) -> int:
    """End of a read of a constant whose name ends at `end`: NAME, NAME.get(...) or NAME[...]."""
    suffix = READ_SUFFIX.match(code, end)
    return balanced_end(code, suffix.end()) if suffix else end


def unconsumed_constants(texts: list[str]) -> list[str]:
    """Constants holding CJK literals that are never read, or read anywhere other than as the whole
    first argument of an executable translation call. The read is NAME, NAME.get(...) or NAME[...];
    concatenation, % or .format inside the argument leave the constant untranslated. Comments and
    string contents do not count. A name is listed once, in declaration order."""
    scanned = [scan(text) for text in texts]
    names = []
    for code, literals in scanned:
        names += [name for name, start, end in constants(code)
                  if any(start <= literal.start < end and CJK.search(literal.value) for literal in literals)]
    bad = []
    for name in dict.fromkeys(names):
        reads = good = 0
        for code, _ in scanned:
            declared = [(start, end) for other, start, end in constants(code) if other == name]
            arguments = translation_arguments(code)
            for read in re.finditer(rf"(?<!\w)(?:[A-Za-z_]\w*\s*\.\s*)*{name}\b", code):
                if any(start <= read.start() < end for start, end in declared):
                    continue
                reads += 1
                end = constant_read_end(code, read.end())
                good += any(not code[start:read.start()].strip() and not code[end:stop].strip()
                            for start, stop in arguments if start <= read.start() < stop)
        if not reads or good < reads:
            bad.append(name)
    return bad


def cjk_literals(texts: list[str]) -> set[str]:
    return {literal.value for text in texts for literal in scan(text)[1] if CJK.search(literal.value)}


def english_table(text: str) -> dict[str, str]:
    """Key/value pairs of the `const EN := {…}` dictionary in GDScript source."""
    code, literals = scan(text)
    spans = [(start, end) for name, start, end in constants(code) if name == "EN"]
    inside = [literal for literal in literals if spans and spans[0][0] <= literal.start < spans[0][1]]
    return {key.value: value.value for key, value in zip(inside, inside[1:]) if code[key.end:value.start].strip() == ":"}


def sources() -> list[Path]:
    return sorted(path for path in DEBUGGER.glob("*.gd") if path.name != "i18n.gd")


def literals() -> set[str]:
    return cjk_literals([path.read_text(encoding="utf-8") for path in sources()])


def english() -> dict[str, str]:
    path = DEBUGGER / "i18n.gd"
    return english_table(path.read_text(encoding="utf-8")) if path.is_file() else {}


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
        self.assertEqual([], sorted(literals() - table.keys()))

    def test_english_has_no_cjk(self):
        self.assertEqual([], [key for key, value in english().items() if CJK.search(value)])

    def test_placeholders_match(self):
        self.assertEqual([], [key for key, value in english().items() if placeholders(key) != placeholders(value)])

    def test_title_is_pinned(self):
        self.assertEqual("GDBLE Debugger", english().get("GDBLE 调试工具"))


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

    def test_untranslated_read_beside_translated_read_fails(self):
        body = 'var a := tr(OPERATION_LABELS["read"])\nvar b := OPERATION_LABELS["read"]\n'
        self.assertEqual(["OPERATION_LABELS"], unconsumed_constants([self.OPERATION + body]))

    def test_decorated_translation_argument_fails(self):
        for argument in ['OPERATION_LABELS.get(op, op) + ":"', 'OPERATION_LABELS[op] % [x]',
                         'OPERATION_LABELS[op].format({})', 'OPERATION_LABELS[op] + OPERATION_LABELS[o2]',
                         'OPERATION_LABELS[op] if x else "a"']:
            body = f'var a := tr(OPERATION_LABELS[op])\nvar b := tr({argument})\n'
            self.assertEqual(["OPERATION_LABELS"], unconsumed_constants([self.OPERATION + body]), argument)

    def test_qualified_reads_are_validated(self):
        good = 'var a := tr(OPERATION_LABELS[op])\n'
        for read in ['Controller.OPERATION_LABELS["read"]', 'self.OPERATION_LABELS.get(op)',
                     'tr(self.OPERATION_LABELS.get(op, op) + ":")', 'a.b.OPERATION_LABELS[op]']:
            self.assertEqual(["OPERATION_LABELS"], unconsumed_constants([self.OPERATION + good + f"var b := {read}\n"]), read)

    def test_cross_file_qualified_read_fails(self):
        other = 'const Controller = preload("res://debugger/controller.gd")\nvar a := Controller.OPERATION_LABELS["read"]\n'
        self.assertEqual(["OPERATION_LABELS"], unconsumed_constants([self.OPERATION + "var a := tr(OPERATION_LABELS[op])\n", other]))
        fixed = other.replace('var a := Controller.OPERATION_LABELS["read"]', 'var a := tr(Controller.OPERATION_LABELS["read"])')
        self.assertEqual([], unconsumed_constants([self.OPERATION, fixed]))

    def test_correct_forms_pass(self):
        good = [
            'x = tr("停止扫描") if x else tr("开始扫描")',
            'x = tr("%s失败：%s%s") % [a, b, tr("；请重新订阅")]',
            'x = {"read": tr("读"), "notify": tr("通知")}[p]',
            'x = TranslationServer.translate("%d 字节") % [n]',
            'x = tr("服务  ") + str(u)',
        ]
        for line in good:
            self.assertEqual([], untranslated_literals(line + "\n"), line)
        for body in ['_log(tr(OPERATION_LABELS.get(op, op)))', 'x = tr(OPERATION_LABELS[op])',
                     'x = tr(OPERATION_LABELS)', 'x = tr(\n\tOPERATION_LABELS.get(op, op)\n) + ":"',
                     'x = tr(OPERATION_LABELS.get(op, op) , 1)',
                     'x = tr(self.OPERATION_LABELS.get(op, op))', 'x = tr(Controller.OPERATION_LABELS["read"])']:
            self.assertEqual([], unconsumed_constants([self.OPERATION + body + "\n"]), body)

    def test_comment_does_not_consume_constant(self):
        body = 'var x := OPERATION_LABELS.get(op)\n# _log(tr(OPERATION_LABELS.get(op, op)))\n'
        self.assertEqual(["OPERATION_LABELS"], unconsumed_constants([self.OPERATION + body]))

    def test_string_does_not_consume_constant(self):
        self.assertEqual(["LABEL"], unconsumed_constants(['const LABEL := "标签"\nvar x := tr("LABEL")\n']))

    def test_unwrapped_quote_forms_fail(self):
        for literal in ["'开始扫描'", '"""开始扫描"""', "'''开始扫描'''", 'r"开始扫描"', "&'开始扫描'"]:
            source = f'x = tr("停止扫描") if x else {literal}\n'
            self.assertEqual(1, len(untranslated_literals(source)), source)

    def test_multiline_constant_is_exempt_but_must_be_consumed(self):
        labels = 'const LABELS := {\n\t"read": "读取",\n\t"write": \'写入\',\n}\n'
        self.assertEqual([], untranslated_literals(labels + "x = tr(LABELS[op])\n"))
        self.assertEqual(["LABELS"], unconsumed_constants([labels + "x = LABELS[op]\n"]))
        self.assertEqual([], unconsumed_constants([labels + "x = tr(LABELS[op])\n"]))

    def test_formatting_variants_pass(self):
        good = [
            'x = tr(\n\t"开始扫描"\n)',
            'x = tr(  # why\n\t"开始扫描"\n)',
            'x = self.tr("开始扫描")',
            "x = tr('开始扫描')",
            'x = tr("""开始扫描""")',
            'x = tr (r"开始扫描")',
            'x = tr("扫描 #1")  # a comment may quote "说明"',
        ]
        for source in good:
            self.assertEqual([], untranslated_literals(source + "\n"), source)

    def test_dictionary_coverage_reads_every_quote_form(self):
        texts = ['x = tr(\'开始扫描\') + tr("""停止扫描""")  # "注释"\n']
        self.assertEqual({"开始扫描", "停止扫描"}, cjk_literals(texts))
        table = english_table('const EN := {\n\t\'开始扫描\': \'Start scan\',\n\t"停止扫描": """Stop scan""",\n}\n')
        self.assertEqual({"开始扫描": "Start scan", "停止扫描": "Stop scan"}, table)


if __name__ == "__main__":
    unittest.main()

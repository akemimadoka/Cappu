"""Automated validation for the minimal Cappu VS Code extension (Issue #64 T2)."""

import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXT_DIR = ROOT / "tools" / "editor" / "vscode"


def _collect_regexes(node, out):
    if isinstance(node, dict):
        for key in (
            "match",
            "begin",
            "end",
            "wordPattern",
            "increaseIndentPattern",
            "decreaseIndentPattern",
            "beforeText",
            "afterText",
        ):
            value = node.get(key)
            if isinstance(value, str):
                out.append((key, value))
        for value in node.values():
            _collect_regexes(value, out)
    elif isinstance(node, list):
        for item in node:
            _collect_regexes(item, out)


def _collect_includes(node, out):
    if isinstance(node, dict):
        inc = node.get("include")
        if isinstance(inc, str):
            out.append(inc)
        for value in node.values():
            _collect_includes(value, out)
    elif isinstance(node, list):
        for item in node:
            _collect_includes(item, out)


class VsCodeEditorTests(unittest.TestCase):
    def test_manifest_and_referenced_files_exist(self):
        pkg_path = EXT_DIR / "package.json"
        self.assertTrue(pkg_path.is_file(), f"missing {pkg_path}")
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))

        languages = pkg["contributes"]["languages"]
        self.assertEqual(len(languages), 1)
        lang = languages[0]
        self.assertEqual(lang["id"], "cappu")
        self.assertIn(".cappu", lang["extensions"])
        cfg_path = (EXT_DIR / lang["configuration"]).resolve()
        self.assertTrue(cfg_path.is_file(), f"missing {cfg_path}")

        grammars = pkg["contributes"]["grammars"]
        self.assertEqual(len(grammars), 1)
        grammar = grammars[0]
        self.assertEqual(grammar["language"], "cappu")
        self.assertEqual(grammar["scopeName"], "source.cappu")
        tm_path = (EXT_DIR / grammar["path"]).resolve()
        self.assertTrue(tm_path.is_file(), f"missing {tm_path}")

    def test_language_configuration_regexes_and_match_semicolon_indent(self):
        cfg = json.loads((EXT_DIR / "language-configuration.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["comments"]["lineComment"], "//")
        self.assertEqual(cfg["comments"]["blockComment"], ["/*", "*/"])

        regexes = []
        _collect_regexes(cfg, regexes)
        self.assertTrue(regexes)
        for key, pattern in regexes:
            with self.subTest(key=key, pattern=pattern):
                re.compile(pattern)

        inc = re.compile(cfg["indentationRules"]["increaseIndentPattern"])
        dec = re.compile(cfg["indentationRules"]["decreaseIndentPattern"])
        self.assertIsNotNone(inc.search("fn main() {"))
        self.assertIsNotNone(inc.search("    match x {"))
        self.assertIsNotNone(dec.search("    }"))
        self.assertIsNotNone(dec.search("    };"))
        self.assertIsNotNone(dec.search("    }; // end match"))

    def test_textmate_grammar_structure_includes_and_tokens(self):
        tm = json.loads(
            (EXT_DIR / "syntaxes" / "cappu.tmLanguage.json").read_text(encoding="utf-8")
        )
        self.assertEqual(tm["scopeName"], "source.cappu")
        repo = tm["repository"]

        includes = []
        _collect_includes(tm, includes)
        for inc in includes:
            self.assertTrue(inc.startswith("#"), f"unexpected include {inc}")
            self.assertIn(inc[1:], repo, f"unresolved repository include {inc}")

        # Nested block comments must include themselves recursively.
        block_includes = []
        _collect_includes(repo["block-comment"], block_includes)
        self.assertIn("#block-comment", block_includes)

        regexes = []
        _collect_regexes(tm, regexes)
        for key, pattern in regexes:
            with self.subTest(key=key, pattern=pattern):
                re.compile(pattern)

        # Verify core Cappu keywords, byte escapes, integer suffixes, and wrapping ops.
        keyword_patterns = [
            re.compile(p["match"])
            for p in repo["keywords"]["patterns"]
            if "match" in p
        ]
        for word in (
            "fn",
            "class",
            "struct",
            "union",
            "concept",
            "linear",
            "let",
            "mut",
            "pub",
            "priv",
            "import",
            "as",
            "where",
            "if",
            "else",
            "while",
            "match",
            "case",
            "return",
            "ensures",
            "invariant",
            "ownership",
            "borrows",
            "allow",
            "drop",
            "self",
        ):
            self.assertTrue(
                any(pat.fullmatch(word) for pat in keyword_patterns),
                f"keyword {word!r} not matched",
            )

        # Unadopted RFC keywords must not be prematurely frozen as language keywords.
        for unadopted in ("deinit", "Discard"):
            self.assertFalse(
                any(pat.fullmatch(unadopted) for pat in keyword_patterns),
                f"unadopted RFC keyword {unadopted!r} should not be in keywords",
            )

        byte_escape = re.compile(repo["literals"]["patterns"][0]["patterns"][0]["match"])
        for esc in (r"\n", r"\r", r"\t", r"\0", r"\'", r"\\", r"\x7f", r"\xFF"):
            self.assertIsNotNone(byte_escape.fullmatch(esc), f"byte escape {esc!r} failed")

        int_pat = re.compile(repo["literals"]["patterns"][1]["match"])
        for lit in ("0", "42", "255u8", "100u32", "7usize", "1isize"):
            self.assertIsNotNone(int_pat.fullmatch(lit), f"int literal {lit!r} failed")

        op_pat = re.compile(repo["operators"]["patterns"][0]["match"])
        for op in ("->", "<-", "=>", "::", "+%", "-%", "*%", "&&", "||", "==", "!=", "<=", ">="):
            self.assertIsNotNone(op_pat.fullmatch(op), f"operator {op!r} failed")


if __name__ == "__main__":
    unittest.main()

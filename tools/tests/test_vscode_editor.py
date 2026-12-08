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

        # Verify every Stage 0 reserved word in bootstrap/src/syntax.rs is covered.
        syntax_rs = (ROOT / "bootstrap" / "src" / "syntax.rs").read_text(encoding="utf-8")
        reserved_block = re.search(r"let reserved = \[(.*?)\];", syntax_rs, flags=re.S)
        self.assertIsNotNone(reserved_block, "could not find reserved list in bootstrap/src/syntax.rs")
        reserved_words = re.findall(r'"([^"]+)"', reserved_block.group(1))
        self.assertTrue(reserved_words)

        all_word_patterns = []
        for section in ("keywords", "literals", "types"):
            for entry in repo[section]["patterns"]:
                if "match" in entry:
                    all_word_patterns.append(re.compile(entry["match"]))
        for word in reserved_words:
            self.assertTrue(
                any(pat.fullmatch(word) for pat in all_word_patterns),
                f"Stage 0 reserved word {word!r} not covered by grammar",
            )

        # Contextual words and unadopted RFC keywords must NOT match as bare global keywords.
        keyword_patterns = [
            re.compile(p["match"])
            for p in repo["keywords"]["patterns"]
            if "match" in p
        ]
        for non_global in ("read", "copy", "consume", "allow", "drop", "ownership", "borrows", "case", "deinit", "Discard"):
            self.assertFalse(
                any(pat.fullmatch(non_global) for pat in keyword_patterns),
                f"contextual/unadopted word {non_global!r} must not match as a bare global keyword",
            )

        # Contextual phrases still match in context.
        for phrase in ("pub copy where", "allow drop", "ensures ownership", "ensures borrows"):
            self.assertTrue(
                any(pat.fullmatch(phrase) for pat in keyword_patterns),
                f"contextual phrase {phrase!r} not matched",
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

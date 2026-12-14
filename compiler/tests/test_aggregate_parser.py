"""The aggregate AST checker must reject corrupted observations without a toolchain."""

import copy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from compiler import verify_aggregate_parser as verifier
from compiler import verify_aggregate_reference as reference


def sample():
    source = b"type P = {x:i32,y:i32};fn main()->P{return P{y:2,x:1};}"

    def token(text, begin=0, kind=1):
        at = source.index(text, begin)
        return [kind, at, at + len(text)]

    constructor = source.index(b"P{", source.index(b"return"))
    raw = [2, [
        [[token(b"main"), [0, 0], token(b"P", source.index(b"->")), 0]], [], [[0, 1]],
        [[1, 2, None, None, None, None]],
        [[2, 5, 0, token(b"P", constructor), 0, 0, [0, 2]],
         [1, 1, 1, token(b"1", constructor, 2), 0, 0, [0, 0]],
         [0, 1, 2, token(b"2", constructor, 2), 0, 0, [0, 0]]], [0]],
        [[1, token(b"P"), [0, 2]]],
        [[token(b"x"), token(b"i32"), 0, 0], [token(b"y"), token(b"i32", source.index(b"y")), 0, 0]],
        [[token(b"y", constructor), 0], [token(b"x", constructor), 1]]]
    return raw, source


class AggregateParserFailures(unittest.TestCase):
    def test_mutable_borrow_offset_is_a_separate_keyword(self):
        source = b"fn f(x:usize)->usize{return &  mut x;}"
        raw = [2, [
            [[[1, 3, 4], [0, 1], [1, 15, 20], 0]], [[[1, 5, 6], [1, 7, 12]]], [[0, 1]],
            [[1, 1, None, None, None, None]],
            [[1, 7, 0, [3, 28, 29], 0, 31, [0, 0]],
             [0, 2, 0, [1, 35, 36], 0, 0, [0, 0]]], [0]], [], [], []]
        expected = next(case["expected"] for case in verifier.fixtures() if case["id"] == "C4959")
        self.assertEqual(verifier.read_tree(raw, source), expected)
        for offset in (28, 30, 32, 35, 999):
            raw[1][4][0][5] = offset
            with self.assertRaises(ValueError):
                verifier.read_tree(raw, source)

    def test_duplicate_fixture_names_cannot_hide_coverage(self):
        for module in (verifier, reference):
            data = json.loads(module.FIXTURES.read_text(encoding="utf-8"))
            data["cases"][1]["name"] = data["cases"][0]["name"]
            fake = SimpleNamespace(read_text=lambda **_: json.dumps(data))
            with patch.object(module, "FIXTURES", fake):
                with self.assertRaisesRegex(verifier.LexerFailure, "duplicate"):
                    module.fixtures()

    def test_declaration_order_and_initializer_order_are_distinct(self):
        raw, source = sample()
        tree = verifier.read_tree(raw, source)
        self.assertEqual([f["name"] for f in tree["aggregates"][0]["fields"]], ["x", "y"])
        self.assertEqual(tree["functions"][0]["body"][0], {
            "return": {"record": "P", "fields": [{"name": "y", "value": {"integer": 2}},
                                                   {"name": "x", "value": {"integer": 1}}]}})

    def test_real_negative_controls_reject_corrupted_arenas(self):
        raw, source = sample()
        self.assertEqual(len(verifier.negative_controls(raw, source)), 4)

    def test_duplicate_expression_identity_cannot_hide_a_node(self):
        raw, source = sample()
        raw[1][4][1][0] = 0
        with self.assertRaisesRegex(ValueError, "duplicate"):
            verifier.read_tree(raw, source)

    def test_numeric_types_and_row_widths_are_strict(self):
        for transform in [lambda r: r[3][0].__setitem__(2, True),
                          lambda r: r[1][4][0].__setitem__(0, 2.0),
                          lambda r: r[3][0].append(0)]:
            raw, source = sample()
            transform(raw)
            with self.assertRaises(ValueError):
                verifier.read_tree(raw, source)

    def test_ranges_and_unused_payloads_are_checked(self):
        raw, source = sample()
        changed = copy.deepcopy(raw)
        changed[2][0][2][1] = 3
        with self.assertRaisesRegex(ValueError, "outside"):
            verifier.read_tree(changed, source)
        raw[1][4][1][5] = 1
        with self.assertRaisesRegex(ValueError, "unused"):
            verifier.read_tree(raw, source)


if __name__ == "__main__":
    unittest.main()

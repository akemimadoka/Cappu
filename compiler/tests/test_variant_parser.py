"""Union syntax remains distinct from checked member semantics."""
import copy
import unittest

from compiler import verify_variant_parser as v


def sample():
    source = b"type U = union {x:i32,y:u8};fn main(){}"
    def tok(word, kind=1):
        start = source.index(word)
        return [kind, start, start + len(word)]
    raw = [2, [[[tok(b"main"), [0, 0], None, 0]], [], [[0, 0]], [], [], []],
           [[3, tok(b"U"), [0, 2]]],
           [[tok(b"x"), tok(b"i32"), 0, 0], [tok(b"y"), tok(b"u8"), 0, 0]], []]
    return raw, source, v.fixtures()[0]["expected"]


class VariantParserTests(unittest.TestCase):
    def test_union_has_a_distinct_declaration_kind(self):
        raw, source, expected = sample()
        v.check_tree(raw, source, expected)
        self.assertEqual(expected["aggregates"][0]["kind"], "union")

    def test_existing_kinds_cannot_impersonate_a_union(self):
        raw, source, expected = sample()
        self.assertEqual(len(v.negative_controls(raw, source, expected)), 9)

    def test_source_spans_and_arena_ownership_are_preserved(self):
        for change in [lambda r: r[2][0][1].__setitem__(1, 0),
                       lambda r: r[3][0][1].__setitem__(2, len(sample()[1]) + 1),
                       lambda r: r[2].append(copy.deepcopy(r[2][0])),
                       lambda r: r[1][4].append([0, 1, 0, [2, 0, 1], 0, 0, [0, 0]])]:
            raw, source, expected = sample()
            change(raw)
            with self.assertRaises((ValueError, IndexError, KeyError)):
                v.check_tree(raw, source, expected)

    def test_fixture_boundaries_do_not_certify_constructor_or_member_validity(self):
        cases = v.fixtures()
        self.assertEqual(len(cases), 24)
        self.assertEqual(sum("union_name_offset" in c for c in cases), 15)
        self.assertEqual(sum("diagnostic" in c["expected"] for c in cases), 7)
        for name in ["two-constructor-members-not-certified", "duplicate-member-not-certified",
                     "recursive-union-not-certified", "unused-union-still-closes-check-owners"]:
            case = next(c for c in cases if c["name"] == name)
            self.assertIn("union_name_offset", case)
        capability = next(c for c in cases if c["name"] == "capability-member-keeps-modifier-record")
        self.assertEqual(capability["expected"]["type_uses"][0]["capabilities"][0]["operator"], "+")
        self.assertEqual(capability["expected"]["base"]["aggregates"][-1]["kind"], "union")


if __name__ == "__main__":
    unittest.main()

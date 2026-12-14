"""Union layout and shape identities cannot be confused with sequential records."""
import copy
import unittest

from compiler import verify_types as types
from compiler import verify_variant_types as union
from compiler.tests.test_types import sample, pair_sample


def single():
    data, _, _ = sample()
    source = b"type U = union {x:i32,y:u8};"
    def token(word):
        start = source.index(word)
        return {"kind": 1, "start": start, "end": start + len(word)}
    whole = {"start": 0, "count": 2}
    data["d0"].update(kind=3, name=token(b"U"), fields=whole.copy())
    data["t7"].update(kind=3, fields=whole.copy(), projections=whole.copy())
    data["f0"].update(name=token(b"x"))
    data["f1"] = dict(name=token(b"y"), type_id=3, offset={"Some": 0}, embedded=False, visibility=1)
    data["p0"].update(name=token(b"x"))
    data["p1"] = dict(name=token(b"y"), path={"start": 1, "count": 1})
    data["s1"] = 1
    data.update(fields=2, projections=2, paths=2)
    expected = union.fixtures()[0]["expected"]
    return data, source, expected


def aliases(shared=True):
    data, source, expected = pair_sample("struct", shared)
    source = source.replace(b"struct P", b"union  P").replace(b"struct Q", b"union  Q")
    data["d0"]["kind"] = data["d1"]["kind"] = 3
    for identity in set([data["id0"], data["id1"]]):
        data["t" + str(identity)]["kind"] = 3
    for schema in expected["types"]:
        schema["kind"] = "union"
    return data, source, expected


class VariantTypeTests(unittest.TestCase):
    def test_overlap_and_full_member_metadata_are_checked(self):
        data, source, expected = single()
        types.validate(data, source, expected)
        self.assertEqual(len(union.negative_controls(data, source, expected)), 11)

    def test_union_aliases_share_an_identity_without_relation_hints(self):
        types.validate(*aliases())
        with self.assertRaisesRegex(ValueError, "same shape"):
            types.validate(*aliases(shared=False))

    def test_union_and_struct_use_distinct_shape_pools(self):
        data, source, expected = pair_sample("struct", False)
        source = source.replace(b"struct P", b"union  P")
        data["d0"]["kind"] = data["t7"]["kind"] = 3
        expected["types"][0]["kind"] = "union"
        types.validate(data, source, expected)

    def test_distinct_union_member_types_cannot_share_identity(self):
        data, source, expected = aliases()
        source = source.replace(b"Q{x:i32}", b"Q{x:u32}")
        data["f1"]["type_id"] = 4
        expected["types"][1]["fields"][0]["type"] = "u32"
        with self.assertRaisesRegex(ValueError, "different shapes"):
            types.validate(data, source, expected)

    def test_frozen_matrix_keeps_all_layout_and_boundary_categories(self):
        cases = union.fixtures()
        self.assertEqual(len(cases), 34)
        self.assertEqual(sum("types" in c["expected"] for c in cases), 22)
        self.assertEqual(sum(c["seed_exit"] is None for c in cases), 1)
        for name in ["union-tail-padding-overflows-address-space", "all-zero-storage-members",
                     "nominal-child-identities-are-preserved", "copy-requires-every-member"]:
            self.assertTrue(any(c["name"] == name for c in cases))


if __name__ == "__main__":
    unittest.main()

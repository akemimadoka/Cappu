"""Type/layout observations must retain exact identity, ownership and scalar metadata."""

import copy
import unittest

from compiler import verify_types as verifier


def sample():
    source = b"struct P{x:i32}"
    data = {}
    for count, (prefix, _, _, _) in verifier.TABLES.items():
        data[count] = 0
        for i in range(verifier.CAPS[count]):
            data[prefix + str(i)] = copy.deepcopy(verifier.ZERO[count])
    for i in range(verifier.CAPS["declarations"]):
        data["id" + str(i)] = 0
    for i, (size, alignment) in enumerate([(0, 1), (4, 4), (1, 1), (1, 1), (4, 4), (8, 8), (0, 1)]):
        data[f"t{i}"].update(declaration=1, size=size, alignment=alignment, copyable=True)
    token = lambda start, end: {"kind": 1, "start": start, "end": end}
    span = {"start": 0, "count": 1}
    data["t7"].update(kind=1, declaration=0, fields=span.copy(), projections=span.copy(), size=4, alignment=4, copyable=True)
    data["d0"] = {"kind": 1, "name": token(7, 8), "fields": span.copy()}
    data["id0"] = 7
    data["f0"] = {"name": token(9, 10), "type_id": 1, "offset": {"Some": 0}, "embedded": False, "visibility": 1}
    data["p0"] = {"name": token(9, 10), "path": span.copy()}
    data.update(types=8, declarations=1, fields=1, projections=1, paths=1)
    expected = {"types": [{"name": "P", "kind": "struct", "fields": [
        {"name": "x", "type": "i32", "offset": 0, "embedded": False}],
        "size": 4, "alignment": 4, "copyable": True}], "relations": []}
    return data, source, expected


class TypeObservationFailures(unittest.TestCase):
    def test_valid_observation_preserves_layout_and_owning_projection(self):
        verifier.validate(*sample())

    def test_a_field_offset_is_not_just_a_display_value(self):
        data, source, expected = sample()
        data["f0"]["offset"]["Some"] = 1
        with self.assertRaisesRegex(ValueError, "field layout"):
            verifier.validate(data, source, expected)

    def test_projection_cannot_cross_into_another_type(self):
        data, source, expected = sample()
        data["s0"] = 1
        with self.assertRaisesRegex(ValueError, "foreign type"):
            verifier.validate(data, source, expected)

    def test_numeric_ids_padding_and_unused_rows_are_not_ignored(self):
        for change in [lambda d: d["f0"].__setitem__("type_id", True),
                       lambda d: d.__setitem__("id15", 1),
                       lambda d: d.__setitem__("paths", 2)]:
            data, source, expected = sample()
            change(data)
            with self.assertRaises(ValueError):
                verifier.validate(data, source, expected)

    def test_canonical_type_cannot_claim_a_different_declaration(self):
        data, source, expected = sample()
        data["t7"]["declaration"] = 1
        with self.assertRaisesRegex(ValueError, "canonical owner"):
            verifier.validate(data, source, expected)


if __name__ == "__main__":
    unittest.main()

"""Type/layout observations must retain exact identity, ownership and scalar metadata."""

import copy
import json
import unittest
from unittest.mock import patch

from compiler import verify_types as verifier


def sample():
    source = b"type P = {x:i32};"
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
    data["d0"] = {"kind": 1, "name": token(5, 6), "fields": span.copy(), "copy": {"None": True}, "type_parameters": verifier.ZERO_RANGE.copy()}
    data["id0"] = 7
    data["f0"] = {"name": token(10, 11), "type_id": 1, "offset": {"Some": 0}, "embedded": False, "visibility": 1}
    data["p0"] = {"name": token(10, 11), "path": span.copy()}
    data.update(types=8, declarations=1, fields=1, projections=1, paths=1)
    expected = {"types": [{"name": "P", "kind": "struct", "fields": [
        {"name": "x", "type": "i32", "offset": 0, "embedded": False}],
        "size": 4, "alignment": 4, "copyable": True}], "relations": []}
    return data, source, expected


def pair_sample(kind, shared, second_type="i32"):
    """Two complete declaration observations, with no explicit relation hints."""
    data, _, _ = sample()
    nominal = kind == "class"
    shape = (lambda n, t: f"class {n}{{x:{t}}}") if nominal else (lambda n, t: f"type {n} = {{x:{t}}};")
    source = (shape("P", "i32") + shape("Q", second_type)).encode()
    count = 1 if shared else 2
    data.update(types=7 + count, declarations=2, fields=2, projections=count, paths=count)
    for i in range(7):
        data[f"t{i}"]["declaration"] = 2
    expected = {"types": [], "relations": []}
    for i, (name, ty, identity) in enumerate([("P", "i32", 7), ("Q", second_type, 7 if shared else 8)]):
        start = source.index(name.encode())
        at = source.index(b"x", start)
        token = lambda n: {"kind": 1, "start": n, "end": n + 1}
        span = {"start": i, "count": 1}
        data[f"d{i}"] = {"kind": 2 if nominal else 1, "name": token(start), "fields": span.copy(), "copy": {"None": True}, "type_parameters": verifier.ZERO_RANGE.copy()}
        data[f"id{i}"] = identity
        data[f"f{i}"] = {"name": token(at), "type_id": 1 if ty == "i32" else 4,
                          "offset": {"Some": 0}, "embedded": False, "visibility": 2 if nominal else 1}
        if i == 0 or not shared:
            data[f"t{identity}"].update(kind=2 if nominal else 1, declaration=i, fields=span.copy(),
                                       projections=span.copy(), size=4, alignment=4, copyable=not nominal)
            data[f"p{i}"] = {"name": token(at), "path": span.copy()}
            data[f"s{i}"] = i
        expected["types"].append({"name": name, "kind": kind, "fields": [
            {"name": "x", "type": ty, "offset": 0, "embedded": False}],
            "size": 4, "alignment": 4, "copyable": not nominal})
    return data, source, expected


class TypeObservationFailures(unittest.TestCase):
    def test_valid_observation_preserves_layout_and_owning_projection(self):
        verifier.validate(*sample())

    def test_monomorphic_observer_rejects_template_parameters(self):
        data, source, expected = sample()
        data["d0"]["type_parameters"]["count"] = 1
        with self.assertRaisesRegex(ValueError, "unexpected aggregate type parameters"):
            verifier.validate(data, source, expected)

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

    def test_copy_declaration_must_match_the_schema(self):
        data, source, expected = pair_sample("class", False)
        source = source.replace(b"class Q{x:i32}", b"class Q{x:i32,copy}")
        at = source.index(b"copy")
        with self.assertRaisesRegex(ValueError, "missing Copy declaration"):
            verifier.validate(data, source, {**expected, "types": [expected["types"][0], {**expected["types"][1], "copy": True}]})
        data["d1"]["copy"] = {"Some": {"kind": 1, "start": at, "end": at + 4}}
        with self.assertRaisesRegex(ValueError, "unexpected Copy declaration"):
            verifier.validate(data, source, expected)

    def test_identity_rules_do_not_need_explicit_fixture_relations(self):
        for kind, shared, second_type in [("struct", True, "i32"), ("struct", False, "u32"),
                                          ("class", False, "i32")]:
            with self.subTest(kind=kind, shared=shared, second_type=second_type):
                verifier.validate(*pair_sample(kind, shared, second_type))

    def test_identical_structs_cannot_have_distinct_canonical_ids(self):
        with self.assertRaisesRegex(ValueError, "same shape"):
            verifier.validate(*pair_sample("struct", False))

    def test_classes_cannot_share_a_canonical_id(self):
        with self.assertRaisesRegex(ValueError, "nominal"):
            verifier.validate(*pair_sample("class", True))

    def test_distinct_shapes_cannot_share_a_canonical_id(self):
        with self.assertRaisesRegex(ValueError, "different shapes"):
            verifier.validate(*pair_sample("struct", True, "u32"))

    def test_32_bit_host_stops_before_query_building(self):
        from verify import Failure
        with patch("struct.calcsize", return_value=4), self.assertRaises(Failure) as caught:
            verifier.accept(None, None, None, {})
        self.assertEqual(caught.exception.kind, "unsupported_target")
        self.assertTrue(caught.exception.incomplete)

    def test_frozen_layout_references_cannot_silently_drift(self):
        data = json.loads(verifier.FIXTURES.read_text(encoding="utf-8"))
        data["references"]["C322"][0]["fields"][0]["offset"] = 1
        with patch.object(verifier, "FIXTURES") as fixture:
            fixture.read_text.return_value = json.dumps(data)
            with self.assertRaisesRegex(ValueError, "references drifted"):
                verifier.fixtures()


if __name__ == "__main__":
    unittest.main()

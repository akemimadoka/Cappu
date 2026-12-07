"""Resolved types retain real field ownership and never imply executable IR."""

import copy
import unittest

from compiler import verify_aggregate_typing as verifier


def empty(source, expected):
    data = dict(types=8, functions=1, statements=2, steps=0, length=len(source.encode()))
    for count, (prefix, _, _) in verifier.TABLES.items():
        data[count] = 0
        for i in range(verifier.CAPS[count]):
            data[prefix + str(i)] = copy.deepcopy(verifier.ZERO[count])
    return {"source": source, "expected": expected}, data


def sample():
    case = verifier.fixtures()["cases"][0]
    source = case["source"]
    _, data = empty(source, case["expected"])
    data.update(nodes=5, locals=1, projections=1, constructors=1, initializers=2)
    positions = [(source.index("4"), 1), (source.index("7"), 1),
                 (source.index("Pair{"), 4), (source.rindex("p.x"), 1), (source.rindex("x"), 1)]
    for i, ((at, length), row) in enumerate(zip(positions, case["expected"]["nodes"])):
        data[f"n{i}"].update(**row, start=at, end=at + length)
    data["n2"]["arguments"] = {"start": 0, "count": 2}
    data["n4"]["left"] = 3
    data["l0"]["type_id"] = 7
    data["c0"].update(expression=2, type_id=7, initializers={"start": 0, "count": 2})
    data["i1"].update(syntax=1, field=1, value=1)
    projection = data["p0"]
    projection["item"].update(node=4, base=3, type_id=1, path={"start": 0, "count": 1})
    projection["r0"] = copy.deepcopy(projection["r0"])
    projection["f0"] = copy.deepcopy(projection["f0"])
    projection["r0"].update(kind=1, fields={"start": 0, "count": 2},
                             projections={"start": 0, "count": 2}, size=8, alignment=4, copyable=True)
    field_at = source.index("x")
    projection["f0"].update(name={"kind": 1, "start": field_at, "end": field_at + 1},
                             type_id=1, offset={"Some": 0}, visibility=1)
    return case, data


class AggregateTypeObservations(unittest.TestCase):
    def test_real_projection_and_constructor_mapping(self):
        verifier.validate(*sample())

    def test_foreign_fields_missing_metadata_and_executable_steps_fail(self):
        self.assertEqual(len(verifier.negative_controls(*sample())), 7)

    def test_minimum_i32_uses_a_magnitude_not_a_positive_runtime_value(self):
        source = "fn main()->i32{return -2147483648;}"
        expected = {"nodes": [{"kind": 13, "type_id": 1}, {"kind": 12, "type_id": 1}],
                    "locals": [], "projections": []}
        case, data = empty(source, expected)
        at = source.index("2147483648")
        data.update(types=7, nodes=2, statements=1)
        data["n0"].update(kind=13, type_id=1, start=at, end=at + 10)
        data["n1"].update(kind=12, type_id=1, operator=1, start=at - 1, end=at)
        verifier.validate(case, data)
        # A normal runtime negation cannot adopt the special magnitude token.
        data["n1"]["kind"] = case["expected"]["nodes"][1]["kind"] = 10
        with self.assertRaisesRegex(ValueError, "orphan negative magnitude"):
            verifier.validate(case, data)


if __name__ == "__main__":
    unittest.main()

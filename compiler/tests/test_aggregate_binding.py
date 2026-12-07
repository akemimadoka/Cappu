"""Canonical fields and pending semantic checks are mandatory binding observations."""

import copy
import unittest

from compiler import verify_aggregate_binding as verifier


def sample():
    case = verifier.fixtures()[0]
    source = case["source"].encode("utf-8")
    data = {"functions": 1, "parameters": 0, "bindings": 0, "targets": 0,
            "constructors": 1, "initializers": 2, "source_length": len(source)}
    for prefix, count in verifier.CAPS.items():
        for i in range(count):
            data[prefix + str(i)] = copy.deepcopy(verifier.ZERO[prefix])
    token = lambda word, at=0, kind=1: {"kind": kind, "start": source.index(word, at), "end": source.index(word, at) + len(word)}
    start = source.index(b"P{", source.index(b"return"))
    data["f0"].update(name=token(b"main"), result_type=7)
    data["c0"]["binding"].update(expression=2, type_id=7, initializers={"start": 0, "count": 2})
    data["c0"]["expression"].update(kind=5, token={"Some": token(b"P", start)}, origin=token(b"P", start), arguments={"start": 0, "count": 2})
    data["c0"]["type"].update(kind=1, fields={"start": 0, "count": 2}, projections={"start": 0, "count": 2}, size=8, alignment=4, copyable=True)
    for i, (name, value, field, ty, offset) in enumerate([(b"y", b"2", 1, 4, 4), (b"x", b"1", 0, 1, 0)]):
        row = data[f"i{i}"]
        row["binding"].update(syntax=i, field=field, value=i)
        row["syntax"].update(name=token(name, start), value=i)
        row["field"].update(name=token(name), type_id=ty, offset={"Some": offset}, visibility=1)
        row["expression"].update(kind=1, token={"Some": token(value, start, 2)}, origin=token(value, start, 2))
    return case, source, {"data": {"Some": data}, "failure": {"None": True}, "blocked": True}


class AggregateBindingObservations(unittest.TestCase):
    def test_source_order_maps_to_distinct_canonical_fields(self):
        verifier.validate(*sample())

    def test_corrupted_maps_padding_and_semantic_bypass_fail(self):
        self.assertEqual(len(verifier.negative_controls(*sample())), 7)


if __name__ == "__main__":
    unittest.main()

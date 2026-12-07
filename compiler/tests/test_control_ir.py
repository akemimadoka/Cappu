"""Executable CFG counterexamples; no C compiler or Coq is needed."""

import copy
import unittest

from compiler import verify_control_ir as ir


def loop():
    source = b"fn main()->i32{let mut x=0;while x<2{x=x+1;}return x;}"
    data = {"bits": 64, "labels": 2}
    for count, prefix, _, accessor in ir.TABLES:
        data[count] = 0
        for i in range(ir.CAPS[count]):
            data[f"{prefix}{i}"] = copy.deepcopy(ir.ZERO[accessor])
    nodes = []

    def node(kind, ty, start, end, **fields):
        value = {**copy.deepcopy(ir.ZERO["node"]), "kind": kind, "type_id": ty,
                 "start": start, "end": end, **fields}
        nodes.append(value)
        data[f"n{len(nodes)-1}"] = value
        data[f"o{len(nodes)-1}"] = start

    at = source.index(b"0")
    node(1, 1, at, at + 1)
    at = source.index(b"x<")
    node(7, 1, at, at + 1)
    at = source.index(b"2")
    node(1, 1, at, at + 1)
    at = source.index(b"<")
    node(3, 2, at, at + 1, operator=8, left=1, right=2)
    at = source.index(b"x+")
    node(7, 1, at, at + 1)
    at = source.index(b"1;")
    node(1, 1, at, at + 1)
    at = source.index(b"+")
    node(3, 1, at, at + 1, operator=1, left=4, right=5)
    at = source.rindex(b"x")
    node(7, 1, at, at + 1)
    data["o3"] = nodes[1]["start"]
    data["o6"] = nodes[4]["start"]
    data.update(nodes=8, origins=8, functions=1, locals=1)
    data["f0"] = {"name": {"kind": 1, "start": 3, "end": 7},
                  "parameters": {"start": 0, "count": 0}, "result_type": 1, "body": 0}
    data["l0"] = {"statement": 0, "function": 0, "type_id": 1}
    header = source.index(b"while")
    statement = source.index(b"let")
    body = source.index(b"x=x+")
    rows = [(1, 0, 0, nodes[0]["start"]), (8, 0, 0, statement), (4, 3, 0, header),
            (1, 1, 0, nodes[1]["start"]), (1, 2, 0, nodes[2]["start"]),
            (1, 3, 0, nodes[3]["start"]), (9, 3, 1, header),
            (1, 4, 0, nodes[4]["start"]), (1, 5, 0, nodes[5]["start"]),
            (1, 6, 0, nodes[6]["start"]), (8, 6, 0, body), (10, 0, 0, header),
            (4, 3, 1, header), (1, 7, 0, nodes[7]["start"]), (5, 7, 0, source.index(b"return"))]
    data["steps"] = len(rows)
    for i, (op, node_, label, at) in enumerate(rows):
        data[f"s{i}"] = {"op": op, "node": node_, "function": 0, "label": label, "byte_offset": at}
    return data, source


class ControlIRFailures(unittest.TestCase):
    def test_valid_loop_recomputes_condition_and_reads_current_storage(self):
        data, source = loop()
        ir.validate(data, source)
        result, trace = ir.execute(data, source)
        self.assertEqual(result, {"status": "returned", "value": 2})
        self.assertEqual(trace, ["main"])

    def test_store_is_required_before_a_local_read(self):
        data, source = loop()
        data["s1"]["op"] = 7
        with self.assertRaisesRegex(ValueError, "before definition"):
            ir.validate(data, source)

    def test_backedge_cannot_reuse_a_stale_condition_temporary(self):
        data, source = loop()
        rows = [data[f"s{i}"] for i in range(data["steps"])]
        rows.insert(6, {"op": 4, "node": 3, "function": 0, "label": 2,
                        "byte_offset": source.index(b"while")})
        next(s for s in rows if s["op"] == 10)["label"] = 2
        data["steps"] += 1
        data["labels"] += 1
        for i, row in enumerate(rows):
            data[f"s{i}"] = row
        with self.assertRaisesRegex(ValueError, "before definition"):
            ir.validate(data, source)

    def test_branch_must_have_a_label_in_its_function(self):
        data, source = loop()
        data["s11"]["label"] = 2
        with self.assertRaisesRegex(ValueError, "missing branch target"):
            ir.validate(data, source)

    def test_observation_cannot_hide_rows_or_change_numeric_types(self):
        for field, key, value in [("n0", "type_id", True), ("n0", "type_id", 1.0),
                                   ("n63", "kind", 1), ("n0", "extra", 0)]:
            data, source = loop()
            data[field][key] = value
            with self.subTest(field=field, key=key, value=value), self.assertRaises(ValueError):
                ir.validate(data, source)


if __name__ == "__main__":
    unittest.main()

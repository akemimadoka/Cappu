"""Counterexamples for the source-origin verifier, independent of the parser."""

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compiler import verify_origins


class OriginControls(unittest.TestCase):
    def test_standalone_missing_tool_is_scoped_incomplete_and_restores_cc(self):
        previous = os.environ.get("CC")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "run"
            with contextlib.redirect_stdout(io.StringIO()):
                result = verify_origins.main(["--cappu", "missing-cappu", "--cc", "cappu-no-such-cc",
                                              "--output", str(directory)])
            report = json.loads((directory / "report.json").read_text())
            self.assertEqual(result, 2)
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(report["profile"], "scoped")
            self.assertFalse(report["complete_acceptance"])
            self.assertEqual(report["kind"], "tool_missing")
        self.assertEqual(os.environ.get("CC"), previous)

    def setUp(self):
        self.cases = verify_origins.fixtures()
        self.case = self.cases[0]

    def observation(self):
        origins = self.case["expected"]["origins"]
        return {"status": "returned", "value": {"error": {"None": True}, "data": {"Some": {
            "nodes": len(origins), **{f"o{i}": value for i, value in enumerate(origins)}
        }}}, "issued": [], "consumed": [], "capabilities_consumed": [], "choices_used": 0}

    def test_correct_rows_and_reference_outcomes(self):
        verify_origins.check_origins(self.case, self.observation())
        verify_origins.check_reference(self.case, "source:1:23: error[E4010]: domain\n")
        verify_origins.check_reference(self.cases[-1], json.dumps(self.returned(2)))

    def returned(self, value):
        return {"status": "returned", "value": value, "issued": [], "consumed": [],
                "capabilities_consumed": [], "choices_used": 0}

    def test_operator_offset_cannot_replace_expression_origin(self):
        actual = self.observation()
        actual["value"]["data"]["Some"]["o2"] = 23
        with self.assertRaises(verify_origins.OriginFailure):
            verify_origins.check_origins(self.case, actual)

    def test_missing_node_cannot_hide_an_unobserved_origin(self):
        actual = self.observation()
        actual["value"]["data"]["Some"]["nodes"] -= 1
        with self.assertRaises(verify_origins.OriginFailure):
            verify_origins.check_origins(self.case, actual)

    def test_query_failure_is_not_a_valid_observation(self):
        actual = self.observation()
        actual["value"]["error"] = {"Some": {"code": 1}}
        with self.assertRaises(verify_origins.OriginFailure):
            verify_origins.check_origins(self.case, actual)

    def test_reference_requires_exact_trap_code_and_position(self):
        for output in ["source:1:24: error[E4010]: domain", "source:1:23: error[E4004]: fuel",
                       "source:1:23: error[E4010]: domain\nerror[E4004]: fuel"]:
            with self.subTest(output=output), self.assertRaises(verify_origins.OriginFailure):
                verify_origins.check_reference(self.case, output)

    def test_reference_return_requires_value_and_no_hidden_effects(self):
        for actual in [self.returned(3), {**self.returned(2), "issued": [0]},
                       {**self.returned(2), "choices_used": 1}, self.returned(2.0),
                       {"status": "returned", "value": 2}]:
            with self.subTest(actual=actual), self.assertRaises(verify_origins.OriginFailure):
                verify_origins.check_reference(self.cases[-1], json.dumps(actual))

    def test_query_requires_exact_option_shape_types_and_no_effects(self):
        for edit in [lambda x: x.update(issued=[123]), lambda x: x.update(choices_used=1),
                     lambda x: x["value"]["data"].update({"None": True}),
                     lambda x: x["value"]["data"]["Some"].update(nodes=3.0),
                     lambda x: x["value"]["data"]["Some"].update(o0=22.0)]:
            actual = self.observation()
            edit(actual)
            with self.subTest(actual=actual), self.assertRaises(verify_origins.OriginFailure):
                verify_origins.check_origins(self.case, actual)

    def test_query_checks_the_full_driver_width_and_zero_padding(self):
        actual = self.observation()
        width = len(self.case["expected"]["origins"]) + 1
        key = f"o{width-1}"
        actual["value"]["data"]["Some"][key] = 0
        verify_origins.check_origins(self.case, actual, width=width)
        actual["value"]["data"]["Some"][key] = 1
        with self.assertRaises(verify_origins.OriginFailure):
            verify_origins.check_origins(self.case, actual, width=width)

    def test_duplicate_json_keys_cannot_be_lost_before_checking(self):
        for output in ['{"status":"returned","status":"trapped"}', '{"value":NaN}']:
            with self.subTest(output=output), self.assertRaises(verify_origins.OriginFailure):
                verify_origins.decode(output, verify_origins.OriginFailure)

    def test_planned_and_duplicate_manifests_are_rejected(self):
        original = json.loads(verify_origins.FIXTURES.read_text(encoding="utf-8"))
        planned = copy.deepcopy(original)
        planned["implementation_status"] = "planned"
        duplicate = copy.deepcopy(original)
        duplicate["cases"][1]["id"] = duplicate["cases"][0]["id"]
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "cases.json"
            for manifest in [planned, duplicate]:
                target.write_text(json.dumps(manifest), encoding="utf-8")
                with patch.object(verify_origins, "FIXTURES", target):
                    with self.assertRaises(verify_origins.OriginFailure):
                        verify_origins.fixtures()


if __name__ == "__main__":
    unittest.main()

"""Counterexamples for the source-origin verifier, independent of the parser."""

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compiler import verify_origins


class OriginControls(unittest.TestCase):
    def setUp(self):
        self.cases = verify_origins.fixtures()
        self.case = self.cases[0]

    def observation(self):
        origins = self.case["expected"]["origins"]
        return {"status": "returned", "value": {"error": {"None": True}, "data": {"Some": {
            "nodes": len(origins), **{f"o{i}": value for i, value in enumerate(origins)}
        }}}}

    def test_correct_rows_and_reference_outcomes(self):
        verify_origins.check_origins(self.case, self.observation())
        verify_origins.check_reference(self.case, "source:1:23: error[E4010]: domain\n")
        verify_origins.check_reference(self.cases[-1], json.dumps({"status": "returned", "value": 2}))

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
        for output in ["source:1:24: error[E4010]: domain", "source:1:23: error[E4004]: fuel"]:
            with self.subTest(output=output), self.assertRaises(verify_origins.OriginFailure):
                verify_origins.check_reference(self.case, output)

    def test_reference_return_requires_value_and_no_hidden_effects(self):
        for actual in [{"status": "returned", "value": 3},
                       {"status": "returned", "value": 2, "issued": [0]},
                       {"status": "returned", "value": 2, "choices_used": 1}]:
            with self.subTest(actual=actual), self.assertRaises(verify_origins.OriginFailure):
                verify_origins.check_reference(self.cases[-1], json.dumps(actual))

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

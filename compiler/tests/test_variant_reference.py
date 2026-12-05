"""Frozen A4c seed expectations and strict reference boundaries."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from compiler import verify_variant_reference as variant
from compiler import verify_resource_reference as reference


class VariantReferenceTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(variant.FIXTURES.read_text(encoding="utf-8"))

    def test_frozen_matrix(self):
        cases = variant.validate(self.data)
        self.assertEqual(len(cases), 53)
        self.assertEqual(cases[0]["id"], "C1500")
        self.assertEqual(cases[-1]["id"], "C1552")
        self.assertEqual(sum(c["stdlib"] for c in cases), 16)
        self.assertIn("\r\n", next(c for c in cases if c["id"] == "C1539")["source"])

    def test_strict_fixture_scalars_and_identity_metadata(self):
        for field, value in [("schema", True), ("schema", 1.0)]:
            bad = copy.deepcopy(self.data)
            bad[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                variant.validate(bad)
        for field, value in [("target_bits", 64.0), ("stdlib", 1), ("events", [False]), ("source", "")]:
            bad = copy.deepcopy(self.data)
            bad["cases"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                variant.validate(bad)
        for value in [False, 0.0]:
            bad = copy.deepcopy(self.data)
            bad["cases"][0]["expected"]["choices_used"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                variant.validate(bad)
        bad = copy.deepcopy(self.data)
        bad["cases"][16]["expected"]["issued"][0]["id"] = False
        with self.assertRaises(ValueError):
            variant.validate(bad)

    def test_ids_groups_and_range_boundaries_are_not_optional(self):
        mutations = [lambda d: d["cases"].pop(),
                     lambda d: d["cases"].reverse(),
                     lambda d: d["cases"][1].__setitem__("id", "C1500"),
                     lambda d: d["cases"][0].__setitem__("group", "unknown"),
                     lambda d: d["cases"][18]["expected"].__setitem__("status", "rejected")]
        for change in mutations:
            bad = copy.deepcopy(self.data)
            change(bad)
            with self.assertRaises(ValueError):
                variant.validate(bad)

    def test_actual_protocol_cannot_use_bool_or_float_as_integer(self):
        case = self.data["cases"][9]
        for field, value in [("value", False), ("value", 0.0), ("choices_used", False)]:
            actual = copy.deepcopy(case["expected"])
            actual[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                reference.check(case, json.dumps(actual), "")
        case = self.data["cases"][16]
        actual = copy.deepcopy(case["expected"])
        actual["capabilities_consumed"][0]["resource"] = False
        with self.assertRaises(ValueError):
            reference.check(case, json.dumps(actual), "")

    def test_reference_mode_stays_seed_only_before_completion(self):
        self.data["implementation_status"] = "active"
        cases = variant.validate(self.data)
        with tempfile.TemporaryDirectory() as tmp:
            recorder = SimpleNamespace(directory=Path(tmp), run=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stop before tool execution")))
            result = {}
            with patch.object(variant, "fixtures", return_value=cases), self.assertRaises(RuntimeError):
                variant.accept(recorder, Path("not-run"), "not-run", result)
            self.assertEqual(result["mode"], "seed-only")
            self.assertIs(result["f0_variants_verified"], False)
            self.assertIs(result["native_reference_programs_verified"], False)
            self.assertEqual(result["status"], "incomplete")


if __name__ == "__main__":
    unittest.main()

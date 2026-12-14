"""A resource frontend gate needs evidence from every implemented layer."""
import contextlib
import importlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import verify


class ResourceGateTests(unittest.TestCase):
    def test_coverage_includes_all_implemented_layers(self):
        self.assertEqual([name for name, _ in verify.RESOURCE_CHECK_SUITES], [
            "parser", "ownership-parser", "signatures", "binding", "model",
            "variant-parser", "variant-types", "variant-reference", "variant-model",
            "typing", "storage", "contracts", "moves", "flow", "destructors", "cleanup-ir", "resource-c11",
        ])
        verify.validate_resource_groups()
        grouped = [suite for members in verify.RESOURCE_CHECK_GROUPS.values() for suite in members]
        self.assertEqual(set(grouped), {name for name, _ in verify.RESOURCE_CHECK_SUITES})
        self.assertEqual(len(grouped), len(verify.RESOURCE_CHECK_SUITES))

    def test_validate_resource_groups_rejects_gaps_duplicates_unknown_and_empty(self):
        base = {k: v for k, v in verify.RESOURCE_CHECK_GROUPS.items()}
        missing = {**base, "f0-resource-flow": ()}
        with self.assertRaises(verify.Failure):
            verify.validate_resource_groups(missing)
        dup = {**base, "f0-resource-flow": ("flow", "parser")}
        with self.assertRaises(verify.Failure):
            verify.validate_resource_groups(dup)
        unknown = {**base, "f0-resource-flow": ("flow", "ghost-suite")}
        with self.assertRaises(verify.Failure):
            verify.validate_resource_groups(unknown)

    def exercise_group(self, gate_name, stop=None):
        suite_names = verify.RESOURCE_CHECK_GROUPS[gate_name]
        suite_map = dict(verify.RESOURCE_CHECK_SUITES)
        ctx = SimpleNamespace(report={}, recorder=object(), binary=Path("cappu"), cc="cc")
        seen = []
        with contextlib.ExitStack() as stack:
            for name in suite_names:
                module = importlib.import_module(suite_map[name])
                def observe(recorder, binary, cc, result, name=name):
                    self.assertIs(recorder, ctx.recorder)
                    self.assertEqual(binary, ctx.binary)
                    self.assertEqual(cc, ctx.cc)
                    seen.append(name)
                    if name != stop:
                        result["status"] = "passed"
                stack.enter_context(patch.object(module, "accept", side_effect=observe))
            if stop is None:
                verify._run_resource_suite_group(ctx, gate_name, suite_names)
            else:
                with self.assertRaises(verify.Failure) as raised:
                    verify._run_resource_suite_group(ctx, gate_name, suite_names)
                self.assertTrue(raised.exception.incomplete)
                self.assertEqual(raised.exception.kind, "incomplete_evidence")
                self.assertIn(f"resource suite {stop} did not finish", str(raised.exception))
        return ctx.report[gate_name.replace("-", "_")], seen

    def test_finished_static_checks_do_not_claim_user_resource_codegen(self):
        all_seen = []
        all_manifests = {}
        for gate_name, suite_names in verify.RESOURCE_CHECK_GROUPS.items():
            with self.subTest(gate=gate_name):
                result, seen = self.exercise_group(gate_name)
                self.assertEqual(seen, list(suite_names))
                self.assertEqual(result["status"], "passed")
                self.assertIs(result["source_frontend_verified"], True)
                self.assertIs(result["user_resource_codegen_verified"], False)
                self.assertEqual(set(result["manifests"]), set(seen))
                all_seen.extend(seen)
                all_manifests.update(result["manifests"])
        self.assertEqual(set(all_seen), {name for name, _ in verify.RESOURCE_CHECK_SUITES})
        self.assertIn("overlap_sha256", all_manifests["flow"])

    def test_unfinished_suite_blocks_the_group_result(self):
        for gate_name, suite_names in verify.RESOURCE_CHECK_GROUPS.items():
            for name in suite_names:
                with self.subTest(gate=gate_name, suite=name):
                    result, seen = self.exercise_group(gate_name, stop=name)
                    # Suites are independent and all run; the unfinished one blocks the result.
                    self.assertEqual(seen, list(suite_names))
                    self.assertEqual(result["status"], "incomplete")
                    self.assertIs(result["source_frontend_verified"], False)
                    self.assertIs(result["user_resource_codegen_verified"], False)


if __name__ == "__main__":
    unittest.main()

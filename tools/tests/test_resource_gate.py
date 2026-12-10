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
            "typing", "storage", "contracts", "moves", "flow", "destructors", "cleanup-ir", "resource-c11",
        ])

    def exercise(self, stop=None):
        ctx = SimpleNamespace(report={}, recorder=object(), binary=Path("cappu"), cc="cc")
        seen = []
        with contextlib.ExitStack() as stack:
            for name, module_name in verify.RESOURCE_CHECK_SUITES:
                module = importlib.import_module(module_name)
                def observe(recorder, binary, cc, result, name=name):
                    self.assertIs(recorder, ctx.recorder)
                    self.assertEqual(binary, ctx.binary)
                    self.assertEqual(cc, ctx.cc)
                    seen.append(name)
                    if name != stop:
                        result["status"] = "passed"
                stack.enter_context(patch.object(module, "accept", side_effect=observe))
            if stop is None:
                verify._run_resource_checks(ctx)
            else:
                with self.assertRaises(verify.Failure) as raised:
                    verify._run_resource_checks(ctx)
                self.assertTrue(raised.exception.incomplete)
                self.assertEqual(raised.exception.kind, "incomplete_evidence")
                self.assertIn(f"resource suite {stop} did not finish", str(raised.exception))
        return ctx.report["f0_resource_checks"], seen

    def test_finished_static_checks_do_not_claim_user_resource_codegen(self):
        result, seen = self.exercise()
        self.assertEqual(seen, [name for name, _ in verify.RESOURCE_CHECK_SUITES])
        self.assertEqual(result["status"], "passed")
        self.assertIs(result["source_frontend_verified"], True)
        self.assertIs(result["user_resource_codegen_verified"], False)
        self.assertEqual(set(result["manifests"]), set(seen))
        self.assertIn("overlap_sha256", result["manifests"]["flow"])

    def test_unfinished_suite_blocks_the_combined_result(self):
        for name, _ in verify.RESOURCE_CHECK_SUITES:
            with self.subTest(suite=name):
                result, seen = self.exercise(stop=name)
                # Suites are independent and all run; the unfinished one blocks the result.
                self.assertEqual(seen, [suite for suite, _ in verify.RESOURCE_CHECK_SUITES])
                self.assertEqual(result["status"], "incomplete")
                self.assertIs(result["source_frontend_verified"], False)
                self.assertIs(result["user_resource_codegen_verified"], False)


if __name__ == "__main__":
    unittest.main()

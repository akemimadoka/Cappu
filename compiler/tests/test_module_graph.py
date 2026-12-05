"""Tool-independent controls for the A5.1 module-graph differential verifier."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compiler import verify_module_graph


class ModuleGraphVerifierTests(unittest.TestCase):
    def test_standalone_missing_tool_retains_incomplete_scoped_report(self):
        previous = os.environ.get("CC")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "run"
            with contextlib.redirect_stdout(io.StringIO()):
                result = verify_module_graph.main([
                    "--cappu", "missing-cappu",
                    "--cc", "cappu-no-such-cc",
                    "--output", str(directory),
                ])
            self.assertEqual(result, 2)
            report = json.loads((directory / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(report["kind"], "tool_missing")
            self.assertEqual(report["profile"], "scoped")
            self.assertFalse(report["complete_acceptance"])
        self.assertEqual(os.environ.get("CC"), previous)

    def test_required_cases_cannot_be_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cases.json"
            path.write_text(json.dumps({"schema": 1, "cases": []}), encoding="utf-8")
            with patch.object(verify_module_graph, "FIXTURES", path):
                with self.assertRaisesRegex(verify_module_graph.LexerFailure, "missing or repeated"):
                    verify_module_graph.fixtures()

    def test_unstable_p_prefix_and_wrong_code_are_rejected(self):
        ok_case = next(c for c in verify_module_graph.fixtures() if c["id"] == "C1003")
        leaked = json.dumps({
            "status": "ok",
            "packages": ["$p0", "dep:a", "dep:b"],
            "modules": ok_case["expected"]["modules"],
            "order": ok_case["expected"]["order"],
            "imports": ok_case["expected"]["imports"],
        }).encode("utf-8")
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, "", {"value": {"ok": True, "code": 0}}, leaked)

        err_case = next(c for c in verify_module_graph.fixtures() if c["id"] == "C1021")
        wrong_err = json.dumps({"status": "error", "code": "E1010", "line": 1}).encode("utf-8")
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(err_case, "E1011", {"value": {"ok": False, "code": 1010}}, wrong_err)

    def test_bundle_collector_is_deterministic_and_supports_reversal(self):
        case = next(c for c in verify_module_graph.fixtures() if c["id"] == "C1003")
        with tempfile.TemporaryDirectory() as temporary:
            manifest = verify_module_graph.materialize_case(Path(temporary), case)
            fwd = verify_module_graph.collect_bundle(manifest, reverse_order=False)
            rev = verify_module_graph.collect_bundle(manifest, reverse_order=True)
            self.assertTrue(fwd.startswith(b"CAPPU-PROJECT-BUNDLE 1\n"))
            self.assertTrue(rev.startswith(b"CAPPU-PROJECT-BUNDLE 1\n"))
            self.assertNotEqual(fwd, rev)


if __name__ == "__main__":
    unittest.main()

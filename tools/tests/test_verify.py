"""Failure paths for the acceptance driver: never turn missing evidence green."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import verify


class EvidenceTests(unittest.TestCase):
    def test_m1_manifest_is_mandatory_and_its_diagnostics_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "base.json"
            m1 = root / "m1.json"
            base.write_text(json.dumps({"cases": []}))
            m1.write_text(json.dumps({"cases": [{
                "name": "m1_bad", "source": "bootstrap/tests/m1/field_leak.cappu",
                "decision": "invalid", "diagnostic": "E3002",
            }]}))
            recorder = Mock(directory=root)
            recorder.run.return_value = "error[E3002]"
            with patch("verify.MANIFEST", base), patch("verify.M1_MANIFEST", m1):
                records = verify.native_acceptance(recorder, "compiler", "cc")
                self.assertEqual([record["name"] for record in records], ["m1_bad"])
                self.assertEqual(recorder.run.call_count, 2)
                recorder.run.return_value = "error[E0002]"
                with self.assertRaises(verify.Failure) as raised:
                    verify.native_acceptance(recorder, "compiler", "cc")
                self.assertEqual(raised.exception.kind, "decision_mismatch")

    def test_fixture_names_must_be_unique_across_both_manifests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, m1 = root / "base.json", root / "m1.json"
            fixture = {"cases": [{
                "name": "duplicate", "source": "bootstrap/tests/m1/field_leak.cappu",
                "decision": "invalid",
            }]}
            for path in (base, m1):
                path.write_text(json.dumps(fixture))
            recorder = Mock(directory=root)
            with patch("verify.MANIFEST", base), patch("verify.M1_MANIFEST", m1):
                with self.assertRaises(verify.Failure) as raised:
                    verify.native_acceptance(recorder, "compiler", "cc")
            self.assertEqual(raised.exception.kind, "manifest_error")

    def test_missing_tool_is_incomplete_and_persists_a_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "new"
            with patch("verify.shutil.which", return_value=None):
                report = verify.verify(output)
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(report["kind"], "tool_missing")
            self.assertEqual(json.loads((output / "report.json").read_text())["status"], "incomplete")

    def test_nonzero_proof_or_decision_failure_cannot_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 10)
            for kind in ["proof_failure", "decision_mismatch"]:
                with self.assertRaises(verify.Failure) as raised:
                    recorder.run([sys.executable, "-c",
                                  f"print('verification[{kind}]: test'); raise SystemExit(1)"])
                self.assertEqual(raised.exception.kind, kind)
                self.assertFalse(raised.exception.incomplete)
            self.assertTrue(all(command["status"] == "failed" for command in recorder.commands))

    def test_timeout_is_incomplete_and_cannot_count_as_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 0.1)
            with self.assertRaises(verify.Failure) as raised:
                recorder.run([sys.executable, "-c", "import time; time.sleep(10)"], expected=1)
            self.assertTrue(raised.exception.incomplete)
            self.assertEqual(recorder.commands[0]["kind"], "timeout")

    def test_old_evidence_directory_cannot_be_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileExistsError):
                verify.Recorder(Path(tmp), 10)

    def test_unexecuted_or_failed_gates_are_not_success(self):
        self.assertEqual(verify.overall([]), "incomplete")
        self.assertEqual(verify.overall([{"status": "passed"}, {"status": "incomplete"}]), "incomplete")
        self.assertEqual(verify.overall([{"status": "failed"}, {"status": "incomplete"}]), "failed")
        self.assertEqual(verify.overall([{"status": "passed"}]), "passed")


if __name__ == "__main__":
    unittest.main()

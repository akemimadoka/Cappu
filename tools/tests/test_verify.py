"""Failure paths for the acceptance driver: never turn missing evidence green."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import verify


class EvidenceTests(unittest.TestCase):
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

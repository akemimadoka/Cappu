"""Batch driver queries for module_graph and interface must reject stderr and propagate failures."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import verify
from compiler import verify_interface, verify_module_graph
from compiler.verify_lexer import LexerFailure


def _frame(index, output=b"{}", stderr=b"", code=0):
    return f"CAPPU-BATCH-CASE {index} {code} {len(output)} {len(stderr)}\n".encode("ascii") + output + stderr


class ProjectVerifierBatchTests(unittest.TestCase):
    def test_module_graph_and_interface_batch_preserve_args_expected_and_logs(self):
        for label, mod in (("module_graph", verify_module_graph), ("interface", verify_interface)):
            with self.subTest(verifier=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                rec = verify.Recorder(root / "logs", timeout=10)
                rec.run = None  # Success path must not fall back to individual runs.
                specs = [
                    (root / "a.txt", root / "a.json", 5000000, 0),
                    (root / "b.txt", root / "b.json", 5000000, 1),
                ]
                proc = subprocess.CompletedProcess([], 0, _frame(0, b"out0", code=0) + _frame(1, b"out1", code=1), b"")
                with patch("verify.subprocess.run", return_value=proc) as mock_run:
                    got = mod._vm_driver_batch(rec, "cappu", specs)
                self.assertEqual(got, ["out0", "out1"])
                self.assertEqual(mock_run.call_count, 1)
                transport = rec.commands[-1]
                self.assertTrue(transport["batch_transport"])
                self.assertEqual(
                    (rec.directory / transport["cases_file"]).read_text(encoding="utf-8").splitlines(),
                    [f"--input\t{b}\t--output\t{o}\t--fuel\t{f}" for b, o, f, _ in specs],
                )

    def test_unexpected_stderr_is_rejected(self):
        for label, mod in (("module_graph", verify_module_graph), ("interface", verify_interface)):
            with self.subTest(verifier=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                rec = verify.Recorder(root / "logs", timeout=10)
                proc = subprocess.CompletedProcess([], 0, _frame(0, b"{}", b"diag", code=0), b"")
                with patch("verify.subprocess.run", return_value=proc):
                    with self.assertRaises(LexerFailure) as raised:
                        mod._vm_driver_batch(rec, "cappu", [(root / "a.txt", root / "a.json", 5000000, 0)])
                self.assertEqual(raised.exception.kind, "outcome_mismatch")

    def test_protocol_and_exit_failures_propagate_without_retry(self):
        for label, mod in (("module_graph", verify_module_graph), ("interface", verify_interface)):
            for payload, kind, incomplete in (
                (_frame(0)[:-1], "batch_protocol_error", True),
                (_frame(0, code=3), "execution_failure", False),
            ):
                with self.subTest(verifier=label, kind=kind), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    rec = verify.Recorder(root / "logs", timeout=10)
                    proc = subprocess.CompletedProcess([], 0, payload, b"")
                    with patch("verify.subprocess.run", return_value=proc) as mock_run:
                        with self.assertRaises(verify.Failure) as raised:
                            mod._vm_driver_batch(rec, "cappu", [(root / "a.txt", root / "a.json", 5000000, 0)])
                    self.assertEqual(raised.exception.kind, kind)
                    self.assertEqual(raised.exception.incomplete, incomplete)
                    self.assertEqual(mock_run.call_count, 1)


if __name__ == "__main__":
    unittest.main()

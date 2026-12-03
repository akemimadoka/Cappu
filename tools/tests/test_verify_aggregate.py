"""Tool-independent controls for the aggregate Coq acceptance protocol."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import verify
from formal import verify_aggregate as aggregate


class AggregateEvidenceTests(unittest.TestCase):
    def test_cli_gate_failure_uses_the_running_drivers_exception_type(self):
        # Run the actual __main__ entry point with a faulting imported gate;
        # importing verify a second time must not escape its Failure handler.
        code = """
import runpy, sys, tempfile
from pathlib import Path
def trace(frame, event, arg):
    if frame.f_code.co_name == 'main' and frame.f_globals.get('__file__', '').endswith('verify.py'):
        sys.settrace(None)
        import verify
        def fail(ctx):
            raise verify.Failure('proof_failure', 'imported gate fault')
        gate = verify.Gate('injected-proof', fail)
        frame.f_globals['profile_gates'] = lambda profile: [gate]
sys.settrace(trace)
with tempfile.TemporaryDirectory() as tmp:
    sys.argv = ['verify.py', '--full', '--output', str(Path(tmp)/'run')]
    try:
        runpy.run_path('verify.py', run_name='__main__')
    except SystemExit as error:
        assert error.code == 1, error.code
    import json
    data = json.loads((Path(tmp)/'run/report.json').read_text())
    assert data['status'] == 'failed', data
    assert data['stages'][0]['kind'] == 'proof_failure', data
    assert data['complete_acceptance'] is False, data
"""
        result = subprocess.run([sys.executable, "-c", code], cwd=verify.ROOT,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_fixed_structure_oracle_is_distinct_from_checker_decision(self):
        cases = aggregate.fixtures()
        self.assertEqual(len(cases), 15)
        partial = next(c for c in cases if c["name"] == "partial_capabilities")
        proof = aggregate.proof(partial)
        self.assertIn("[(0,0)] [(0,[0])]", proof)
        self.assertIn("cappu_expected_shapes", proof)
        self.assertIn("cappu_signatures_valid", proof)
        negative = next(c for c in cases if c["name"] == "duplicate_route")
        self.assertIn("cappu_agg_checked = false", aggregate.proof(negative))
        self.assertIn("~ Forall valid_agg_signature", aggregate.proof(negative))
        boundary = next(c for c in cases if c["name"] == "body_identity_violation")
        self.assertEqual(boundary["frontend"], "invalid")
        self.assertTrue(boundary["signature_valid"])

    def check_manifest(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cases.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            return aggregate.fixtures(path)

    def test_manifest_cannot_remove_verdicts_or_confuse_profiles(self):
        data = json.loads(aggregate.MANIFEST.read_text(encoding="utf-8"))
        bad = []
        for key, value in [("signature_valid", 1), ("projectable", "yes"),
                           ("frontend", "failure"), ("source", "../escaping.cappu")]:
            change = copy.deepcopy(data)
            change["cases"][0][key] = value
            bad.append(change)
        change = copy.deepcopy(data)
        change["cases"].append(copy.deepcopy(change["cases"][0]))
        bad.append(change)
        for predicate in [lambda c: c.get("signature_valid") is not False,
                          lambda c: c["name"] != "body_identity_violation",
                          lambda c: c["projectable"]]:
            change = copy.deepcopy(data)
            change["cases"] = [c for c in change["cases"] if predicate(c)]
            bad.append(change)
        for change in bad:
            with self.subTest(change=change), self.assertRaises(verify.Failure) as error:
                self.check_manifest(change)
            self.assertEqual(error.exception.kind, "manifest_error")

    def test_numeric_structure_rejects_bool_negative_and_untyped_fields(self):
        template = aggregate.fixtures()[0]["signatures"][0]
        for value in [True, -1, "0"]:
            change = copy.deepcopy(template)
            change["inputs"][0]["class"] = value
            with self.assertRaises(verify.Failure):
                aggregate.render_signature(change)
        for value in [0, "false", None]:
            change = copy.deepcopy(template)
            change["inputs"][0]["optional"] = value
            with self.assertRaises(verify.Failure):
                aggregate.render_signature(change)

    def test_separate_output_logs_preserve_protocol_and_failure_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "evidence", 10)
            actual = recorder.run([sys.executable, "-c", "import sys; print('payload'); print('diagnostic',file=sys.stderr)"],
                                  separate_stderr=True)
            self.assertEqual(actual.strip(), "payload")
            record = recorder.commands[-1]
            self.assertEqual((recorder.directory / record["stderr_log"]).read_text().strip(), "diagnostic")
            with self.assertRaises(verify.Failure) as error:
                recorder.run([sys.executable, "-c", "import sys; print('verification[proof_failure]',file=sys.stderr); sys.exit(1)"],
                             separate_stderr=True)
            self.assertEqual(error.exception.kind, "proof_failure")
            self.assertEqual(recorder.commands[-1]["status"], "failed")

    def test_split_stream_timeout_is_incomplete_and_keeps_both_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "evidence", 0.5)
            with self.assertRaises(verify.Failure) as error:
                recorder.run([sys.executable, "-c", "import time,sys; print('partial',flush=True); print('stderr',file=sys.stderr,flush=True); time.sleep(10)"],
                             separate_stderr=True)
            self.assertTrue(error.exception.incomplete)
            record = recorder.commands[-1]
            self.assertEqual(record["status"], "incomplete")
            self.assertTrue((recorder.directory / record["log"]).is_file())
            self.assertTrue((recorder.directory / record["stderr_log"]).is_file())

    def test_invalid_export_stdout_stderr_and_proof_failures_cannot_pass(self):
        cases = aggregate.fixtures()
        positive = next(c for c in cases if c["name"] == "pair_routes")
        boundary = next(c for c in cases if c["name"] == "borrowed")
        for case, export, diagnostic, proof_failure in [
            (boundary, "Definition cappu_agg_signatures := [].", "E0002", False),
            (boundary, "", "other diagnostic", False),
            (positive, "coq text", "unexpected warning", False),
            (positive, "coq text", "", True),
        ]:
            with tempfile.TemporaryDirectory() as tmp:
                recorder = verify.Recorder(Path(tmp) / "run", 10)
                def run(command, **kwargs):
                    if "emit-coq-aggregates" in command:
                        path = recorder.directory / "export.stderr.log"
                        path.write_text(diagnostic, encoding="utf-8")
                        recorder.commands.append({"stderr_log": path.name})
                        return export
                    if command[0] == "coqc" and "AggregateCase" in str(command[-1]) and proof_failure:
                        raise verify.Failure("proof_failure", "injected Coq failure")
                    return ""
                with patch.object(recorder, "run", side_effect=run), patch.object(aggregate, "fixtures", return_value=[case]):
                    with self.assertRaises(verify.Failure) as error:
                        aggregate.accept(recorder, "compiler")
                self.assertEqual(error.exception.kind, "proof_failure" if proof_failure else "profile_mismatch")


if __name__ == "__main__":
    unittest.main()

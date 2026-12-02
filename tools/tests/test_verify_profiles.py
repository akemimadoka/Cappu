"""Core/full boundaries and CI reports must not accept missing evidence."""
import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import verify
from tools import ci_report


class ProfileTests(unittest.TestCase):
    def test_core_needs_only_rust_and_excludes_native_and_coq(self):
        selected = verify.profile_gates("core")
        self.assertEqual([g.name for g in selected], [
            "verifier-core", "rust-format", "rust-clippy", "rust-core-tests",
        ])
        self.assertEqual(verify.required_tools(selected, "missing-cc"), ["cargo", "rustc"])
        self.assertTrue(set(g.name for g in selected) < set(g.name for g in verify.profile_gates("full")))
        with patch("verify.GATES", (verify.Gate("full-only", lambda ctx: None),)):
            with self.assertRaises(verify.Failure):
                verify.profile_gates("core")
        with self.assertRaises(ValueError):
            verify.profile_gates("unknown")

    def test_cli_defaults_to_core_and_full_requires_explicit_selection(self):
        for flags, expected in [([], "core"), (["--full"], "full"),
                                (["--profile", "full"], "full")]:
            with patch("verify.verify", return_value={"status": "passed"}) as run:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(verify.main(flags), 0)
                self.assertEqual(run.call_args.kwargs["profile"], expected)

    def test_partial_gates_cannot_claim_full_acceptance(self):
        toy = verify.Gate("toy", lambda ctx: None)
        with tempfile.TemporaryDirectory() as tmp:
            with patch("verify.shutil.which", return_value=None), contextlib.redirect_stdout(io.StringIO()):
                report = verify.run_gates(Path(tmp) / "new", gates=(toy,))
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["complete_acceptance"])

    def test_core_failure_and_timeout_are_not_success(self):
        for incomplete, expected in [(False, "failed"), (True, "incomplete")]:
            def fail(ctx):
                raise verify.Failure("timeout" if incomplete else "gate_failure", "test",
                                     incomplete=incomplete)
            with tempfile.TemporaryDirectory() as tmp:
                with patch("verify.shutil.which", return_value=None), contextlib.redirect_stdout(io.StringIO()):
                    report = verify.run_gates(Path(tmp) / "new", gates=(verify.Gate("toy", fail),),
                                              complete_acceptance=False, profile="core")
            self.assertEqual(report["status"], expected)
            self.assertFalse(report["complete_acceptance"])

    def report(self, profile):
        return {"schema": 1, "status": "passed", "profile": profile,
                "revision": "tested-sha", "worktree": [],
                "complete_acceptance": profile == "full",
                "stages": [{"name": g.name, "status": "passed"}
                           for g in verify.profile_gates(profile)]}

    def test_ci_accepts_only_the_exact_profile_and_revision(self):
        for profile in ["core", "full"]:
            report = self.report(profile)
            self.assertTrue(ci_report.validate(report, profile, "tested-sha"))
            mutations = [
                {"profile": "scoped"}, {"revision": "old-sha"}, {"worktree": [" M verify.py"]},
                {"status": "failed"}, {"status": "incomplete"}, {"complete_acceptance": None},
                {"complete_acceptance": profile != "full"}, {"stages": []},
                {"stages": report["stages"][:-1]},
                {"stages": [*report["stages"], report["stages"][0]]},
                {"stages": [*report["stages"][:-1], {"name": "unknown", "status": "passed"}]},
            ]
            for change in mutations:
                with self.subTest(profile=profile, change=change):
                    self.assertFalse(ci_report.validate({**report, **change}, profile, "tested-sha"))
            for status in ["failed", "incomplete"]:
                bad = copy.deepcopy(report)
                bad["stages"][0]["status"] = status
                self.assertFalse(ci_report.validate(bad, profile, "tested-sha"))
        self.assertFalse(ci_report.validate(self.report("core"), "full", "tested-sha"))

    def test_missing_or_malformed_reports_fail_and_leave_a_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, summary = Path(tmp) / "report.json", Path(tmp) / "summary.md"
            for content in [None, "{", "null", "[]", json.dumps({"stages": [None]})]:
                if content is not None:
                    report.write_text(content, encoding="utf-8")
                self.assertEqual(ci_report.main([
                    "--report", str(report), "--summary", str(summary),
                    "--profile", "full", "--revision", "tested-sha",
                ]), 1)
                self.assertTrue(summary.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

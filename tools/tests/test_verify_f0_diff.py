"""Differential verdicts require completed analysis, not a matching exit code."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import verify
from tools import f0_diff as diff


def outcome(stage=0, phase=0, code=0):
    return {"status": "returned", "value": {"stage": stage, "phase": phase, "code": code},
            "issued": [], "consumed": [], "capabilities_consumed": [], "choices_used": 0}


def multifile_outcome(stage=0, ok=True, code=0, reason=0):
    return {
        "status": "returned",
        "value": {
            "stage": stage,
            "ok": ok,
            "code": code,
            "reason": reason,
            "line": 0,
            "column": 0,
            "modules": 2 if ok else 0,
            "functions": 2 if ok else 0,
            "interfaces": 2 if ok else 0,
        },
        "issued": [],
        "consumed": [],
        "capabilities_consumed": [],
        "choices_used": 0,
    }


class DifferentialProtocolTests(unittest.TestCase):
    def test_only_valid_normal_returns_count_as_acceptance_or_rejection(self):
        self.assertEqual(diff.classify_f0(0, json.dumps(outcome()), ""), "accepted")
        for phase, codes in [(1, [1, 2, 3, 4, 5, 6, 8, 33, 34, 35, 49, 50]),
                             (2, [1, 2, 3, 4, 5, 6, 8])]:
            for code in codes:
                self.assertEqual(diff.classify_f0(3, json.dumps(outcome(3, phase, code)), ""), "rejected")
        for exit_code, value in [(0, outcome(3, 2, 5)), (3, outcome()), (2, outcome(2, 0, 1)),
                                  (3, outcome(3, 2, 9)), (3, outcome(3, 2, 0)), (3, outcome(3, 9, 1))]:
            with self.subTest(value=value), self.assertRaises(diff.DiffFailure):
                diff.classify_f0(exit_code, json.dumps(value), "")

    def test_fuel_and_allocation_limits_are_incomplete_not_rejected(self):
        with self.assertRaises(verify.Failure) as error:
            diff.classify_f0(3, "", "source:12:5: error[E4004]: execution fuel exhausted")
        self.assertTrue(error.exception.incomplete)
        self.assertEqual(error.exception.kind, "execution_fuel_exhausted")
        for phase, code, kind in [(1, 7, "allocation_failure"), (1, 37, "allocation_failure"),
                                  (1, 51, "allocation_failure"), (2, 7, "allocation_failure"),
                                  (1, 38, "profile_limit")]:
            with self.assertRaises(verify.Failure) as error:
                diff.classify_f0(3, json.dumps(outcome(3, phase, code)), "")
            self.assertTrue(error.exception.incomplete)
            self.assertEqual(error.exception.kind, kind)
        with self.assertRaises(verify.Failure) as error:
            diff.classify_f0(1, json.dumps(outcome(1, 0, 2)), "")
        self.assertTrue(error.exception.incomplete)

    def test_malformed_truncated_duplicate_or_typed_wrong_json_fails(self):
        values = ["", "{", "[]", "null", json.dumps({**outcome(), "extra": True}),
                  json.dumps(outcome()).replace('"code": 0', '"code": 0, "code": 0')]
        for field, bad in [("stage", False), ("phase", "0"), ("code", -1), ("code", 256)]:
            change = outcome()
            change["value"][field] = bad
            values.append(json.dumps(change))
        for field, bad in [("status", "trapped"), ("issued", [1]), ("choices_used", False),
                           ("choices_used", 1), ("consumed", [1]), ("capabilities_consumed", [1])]:
            values.append(json.dumps({**outcome(), field: bad}))
        for value in values:
            with self.subTest(value=value), self.assertRaises(diff.DiffFailure):
                diff.classify_f0(0, value, "")
        with self.assertRaises(diff.DiffFailure):
            diff.classify_f0(0, json.dumps(outcome()), "unexpected runtime diagnostic")

    def test_stage0_rejections_need_a_real_static_diagnostic(self):
        self.assertEqual(diff.classify_stage0(0, "checked 2 functions\n", ""), "accepted")
        self.assertEqual(diff.classify_stage0(1, "", "x:1:1: error[E0001]: expected token"), "rejected")
        self.assertEqual(diff.classify_stage0(2, "", "x:1:1: error[E0002]: unsupported"), "unsupported")
        for args in [(0, "", ""), (1, "", "error[E4004]"), (1, "", "crash"),
                     (2, "", "cappu: no file"), (0, "checked 1 functions", "warning")]:
            with self.subTest(args=args), self.assertRaises(diff.DiffFailure):
                diff.classify_stage0(*args)

    def test_unknown_equal_verdicts_cannot_be_counted_as_rejections(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(diff.DiffFailure) as error:
                diff.run_verdicts([("case", "fn main(){}")], lambda p: "unknown", lambda p: "unknown", root)
            self.assertEqual(error.exception.kind, "protocol_failure")
            data = json.loads((root / "cases.json").read_text())
            self.assertEqual(data[0]["status"], "failed")

    def test_incomplete_analysis_persists_case_without_success(self):
        def fail(path):
            raise verify.Failure("execution_fuel_exhausted", "fuel", incomplete=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(verify.Failure):
                diff.run_verdicts([("case", "fn main(){}")], lambda p: "rejected", fail, root)
            data = json.loads((root / "cases.json").read_text())
            self.assertEqual(data[0]["stage0"], "rejected")
            self.assertEqual(data[0]["status"], "incomplete")
            self.assertEqual(data[0]["kind"], "execution_fuel_exhausted")

    def test_duplicate_or_escaping_corpus_names_fail(self):
        for names in [["same", "same"], ["../escape"]]:
            with tempfile.TemporaryDirectory() as tmp, self.assertRaises(diff.DiffFailure) as error:
                diff.run_verdicts([(n, "") for n in names], lambda p: "accepted", lambda p: "accepted", Path(tmp))
            self.assertEqual(error.exception.kind, "corpus_error")

    def test_recorder_allowed_exits_preserve_return_code_and_reject_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "run", 10)
            recorder.run([sys.executable, "-c", "raise SystemExit(3)"], expected=(0, 1, 2, 3), separate_stderr=True)
            self.assertEqual(recorder.commands[-1]["exit"], 3)
            with self.assertRaises(verify.Failure):
                recorder.run([sys.executable, "-c", "raise SystemExit(4)"], expected=(0, 1, 2, 3))
            self.assertEqual(recorder.commands[-1]["status"], "failed")
            for expected in [(), [0], "0", (True,)]:
                with self.assertRaises(ValueError):
                    recorder.run([sys.executable, "-c", "pass"], expected=expected)

    def test_multifile_protocol_classifies_verdicts_and_incompletes(self):
        self.assertEqual(diff.classify_stage0(0, "checked 4 functions in 2 modules\n", "", multifile=True), "accepted")
        with self.assertRaises(diff.DiffFailure):
            diff.classify_stage0(0, "checked 4 functions\n", "", multifile=True)

        self.assertEqual(diff.classify_f0_multifile(0, json.dumps(multifile_outcome()), ""), "accepted")
        self.assertEqual(
            diff.classify_f0_multifile(2, json.dumps(multifile_outcome(0, False, 2, 1)), ""),
            "unsupported",
        )
        for code in sorted(diff.MULTIFILE_LANGUAGE_CODES):
            self.assertEqual(
                diff.classify_f0_multifile(1, json.dumps(multifile_outcome(0, False, code, 1)), ""),
                "rejected",
            )
        # Allocation failures (code=1, reason=99 or module_graph reason=18), fuel exhaustion,
        # and I/O errors must be incomplete, not rejected.
        for alloc_reason in (18, 99):
            with self.subTest(alloc_reason=alloc_reason), self.assertRaises(verify.Failure) as alloc_err:
                diff.classify_f0_multifile(1, json.dumps(multifile_outcome(0, False, 1, alloc_reason)), "")
            self.assertTrue(alloc_err.exception.incomplete)
            self.assertEqual(alloc_err.exception.kind, "allocation_failure")

        with self.assertRaises(verify.Failure) as fuel_err:
            diff.classify_f0_multifile(3, "", "source:1:1: error[E4004]: execution fuel exhausted")
        self.assertTrue(fuel_err.exception.incomplete)
        self.assertEqual(fuel_err.exception.kind, "execution_fuel_exhausted")

        with self.assertRaises(verify.Failure) as io_err:
            diff.classify_f0_multifile(11, json.dumps(multifile_outcome(1, False, 2, 0)), "")
        self.assertTrue(io_err.exception.incomplete)
        self.assertEqual(io_err.exception.kind, "input_io_failure")

        # Protocol mismatches must fail hard.
        for exit_code, payload in [
            (0, multifile_outcome(0, False, 1001, 1)),
            (1, multifile_outcome(0, True, 0, 0)),
            (1, multifile_outcome(0, False, 9999, 1)),
            (1, {**multifile_outcome(0, False, 1001, 1), "extra": 1}),
        ]:
            with self.subTest(payload=payload), self.assertRaises(diff.DiffFailure):
                diff.classify_f0_multifile(exit_code, json.dumps(payload), "")

    def test_multifile_generator_is_deterministic_and_runs_verdicts(self):
        c1 = diff.MultiFileGenerator(diff.DEFAULT_SEED).corpus(8)
        c2 = diff.MultiFileGenerator(diff.DEFAULT_SEED).corpus(8)
        self.assertEqual(c1, c2)
        self.assertEqual(len(c1), len(diff.CURATED_MULTIFILE_CASES) + 8)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = [
                ("mf_ok", {"cappu.toml": '[modules]\nmain = "main.cappu"\n', "main.cappu": "fn main() {}\n"}),
                ("mf_bad", {"cappu.toml": '[modules]\nmain = "main.cappu"\n', "main.cappu": "fn main() { x; }\n"}),
            ]
            summary = diff.run_multifile_verdicts(
                sample,
                lambda n, p: "accepted" if n == "mf_ok" else "rejected",
                lambda n, p: "accepted" if n == "mf_ok" else "rejected",
                root,
            )
            self.assertEqual((summary["accepted"], summary["rejected"]), (1, 1))
            saved = json.loads((root / "multifile-cases.json").read_text(encoding="utf-8"))
            self.assertEqual(len(saved), 2)


if __name__ == "__main__":
    unittest.main()

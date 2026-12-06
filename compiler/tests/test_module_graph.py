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


def _ok_outcome(case):
    exp = case["expected"]
    return {
        "status": "returned",
        "issued": [],
        "consumed": [],
        "capabilities_consumed": [],
        "choices_used": 0,
        "value": {
            "stage": 0,
            "ok": True,
            "code": 0,
            "reason": 0,
            "line": 0,
            "column": 0,
            "packages": len(exp["packages"]),
            "modules": len(exp["modules"]),
            "imports": len(exp["imports"]),
        },
    }


def _ok_bytes(case):
    return json.dumps(case["expected"], separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"


def _err_outcome(code_num, reason=1, line=1, column=1):
    return {
        "status": "returned",
        "issued": [],
        "consumed": [],
        "capabilities_consumed": [],
        "choices_used": 0,
        "value": {
            "stage": 0,
            "ok": False,
            "code": code_num,
            "reason": reason,
            "line": line,
            "column": column,
            "packages": 0,
            "modules": 0,
            "imports": 0,
        },
    }


def _err_bytes(code_str, reason=1, subject="root::main", line=1, column=1):
    payload = {
        "status": "error",
        "code": code_str,
        "reason": reason,
        "subject": subject,
        "line": line,
        "column": column,
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"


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

    def test_required_cases_and_manifest_metadata_cannot_be_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cases.json"
            path.write_text(json.dumps({"schema": 1, "cases": []}), encoding="utf-8")
            with patch.object(verify_module_graph, "FIXTURES", path):
                with self.assertRaisesRegex(verify_module_graph.LexerFailure, "active schema-1 manifest"):
                    verify_module_graph.fixtures()

            path.write_text(
                json.dumps({"schema": 1, "component": "module-graph", "status": "active", "cases": []}),
                encoding="utf-8",
            )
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
        }, separators=(",", ":")).encode("utf-8") + b"\n"
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(
                ok_case,
                f"checked 3 functions in {len(ok_case['expected']['modules'])} modules\n",
                _ok_outcome(ok_case),
                leaked,
            )

        err_case = next(c for c in verify_module_graph.fixtures() if c["id"] == "C1021")
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(
                err_case,
                "a.cappu:1:1: error[E1011]: cyclic import\n",
                _err_outcome(1010),
                _err_bytes("E1010"),
            )

    def test_observation_protocol_rejects_bad_metadata_and_weak_stage0_matches(self):
        ok_case = next(c for c in verify_module_graph.fixtures() if c["id"] == "C1003")
        good_s0 = f"checked 4 functions in {len(ok_case['expected']['modules'])} modules\n"
        good_json = _ok_bytes(ok_case)
        verify_module_graph.check_case_output(ok_case, good_s0, _ok_outcome(ok_case), good_json)

        # Wrong DriverOutcome.packages count
        bad_counts = _ok_outcome(ok_case)
        bad_counts["value"]["packages"] = 99
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, good_s0, bad_counts, good_json)

        # Non-zero DriverOutcome.stage
        bad_stage = _ok_outcome(ok_case)
        bad_stage["value"]["stage"] = 1
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, good_s0, bad_stage, good_json)

        # Bool masquerading as int / int masquerading as bool / non-zero reason / resource effect / extra key
        bool_int = _ok_outcome(ok_case)
        bool_int["value"]["code"] = False
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, good_s0, bool_int, good_json)

        int_bool = _ok_outcome(ok_case)
        int_bool["value"]["ok"] = 1
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, good_s0, int_bool, good_json)

        bad_reason = _ok_outcome(ok_case)
        bad_reason["value"]["reason"] = 99
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, good_s0, bad_reason, good_json)

        nonempty_issued = _ok_outcome(ok_case)
        nonempty_issued["issued"] = ["r0"]
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, good_s0, nonempty_issued, good_json)

        extra_env_key = _ok_outcome(ok_case)
        extra_env_key["unexpected"] = True
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, good_s0, extra_env_key, good_json)

        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph._parse_driver_stdout('{"status":"returned","status":"returned"}', "dup-stdout")

        # Duplicate JSON key or non-canonical whitespace
        dup_json = b'{"status":"ok","status":"ok","packages":["root"],"modules":["root::main"],"order":["root::main"],"imports":[]}\n'
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, good_s0, _ok_outcome(ok_case), dup_json)
        spaced_json = json.dumps(ok_case["expected"], indent=2).encode("utf-8") + b"\n"
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(ok_case, good_s0, _ok_outcome(ok_case), spaced_json)

        # Error case: Stage 0 source snippet mentioning E1011 must NOT satisfy error[E1011]
        err_case = next(c for c in verify_module_graph.fixtures() if c["id"] == "C1018")
        snippet_only = "main.cappu:1:1: error[E0001]: bad\n  // E1011 in comment\n"
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(
                err_case,
                snippet_only,
                _err_outcome(1011, reason=14, line=1, column=1),
                _err_bytes("E1011", reason=14, subject="root::main", line=1, column=1),
            )

        # Error case: DriverOutcome.code disagreeing with payload.code must be rejected
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(
                err_case,
                "proj/main.cappu:1:1: error[E1011]: unknown dependency\n",
                _err_outcome(1010, reason=14, line=1, column=1),
                _err_bytes("E1011", reason=14, subject="root::main", line=1, column=1),
            )

        # Error case: wrong Stage 0 line for load-order-independent diagnostic
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph.check_case_output(
                err_case,
                "proj/main.cappu:9:1: error[E1011]: unknown dependency\n",
                _err_outcome(1011, reason=14, line=1, column=1),
                _err_bytes("E1011", reason=14, subject="root::main", line=1, column=1),
            )

        # Valid error case passes strict checks
        verify_module_graph.check_case_output(
            err_case,
            "proj/main.cappu:1:1: error[E1011]: unknown dependency\n",
            _err_outcome(1011, reason=14, line=1, column=1),
            _err_bytes("E1011", reason=14, subject="root::main", line=1, column=1),
        )

    def test_error_control_rejects_bool_line_column_and_null_subject(self):
        ctrl_out = _err_outcome(1, reason=1, line=0, column=0)
        good_ctrl = _err_bytes("E0001", reason=1, subject="", line=0, column=0)
        verify_module_graph._check_error_control("corrupt-bundle-control", ctrl_out, good_ctrl, "E0001")

        bad_line = b'{"status":"error","code":"E0001","reason":1,"subject":"","line":false,"column":0}\n'
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph._check_error_control("corrupt-bundle-control", ctrl_out, bad_line, "E0001")

        bad_col = b'{"status":"error","code":"E0001","reason":1,"subject":"","line":0,"column":false}\n'
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph._check_error_control("corrupt-bundle-control", ctrl_out, bad_col, "E0001")

        null_subj = b'{"status":"error","code":"E0001","reason":1,"subject":null,"line":0,"column":0}\n'
        with self.assertRaises(verify_module_graph.LexerFailure):
            verify_module_graph._check_error_control("corrupt-bundle-control", ctrl_out, null_subj, "E0001")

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

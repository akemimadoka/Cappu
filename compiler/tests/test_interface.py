"""Tool-independent controls for the A5.2 J1 v1 interface verifier."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compiler import verify_interface


def _err_outcome(cat, code_num, reason=1, line=1, column=1):
    return {
        "status": "returned",
        "issued": [],
        "consumed": [],
        "capabilities_consumed": [],
        "choices_used": 0,
        "value": {
            "stage": 0,
            "ok": False,
            "category": cat,
            "code": code_num,
            "reason": reason,
            "line": line,
            "column": column,
            "exports": 0,
            "deps": 0,
        },
    }


def _err_bytes(cat_name, code_str, reason=1, line=1, column=1):
    payload = {
        "category": cat_name,
        "code": code_str,
        "column": column,
        "line": line,
        "reason": reason,
        "status": "error",
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"


class InterfaceVerifierTests(unittest.TestCase):
    def test_standalone_missing_tool_retains_incomplete_scoped_report(self):
        previous = os.environ.get("CC")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "run"
            with contextlib.redirect_stdout(io.StringIO()):
                result = verify_interface.main([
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

    def test_required_cases_and_manifest_metadata_enforced(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cases.json"
            path.write_text(json.dumps({"schema": 1, "cases": []}), encoding="utf-8")
            with patch.object(verify_interface, "FIXTURES", path):
                with self.assertRaisesRegex(verify_interface.LexerFailure, "active schema-1 manifest"):
                    verify_interface.fixtures()

            path.write_text(
                json.dumps({"schema": 1, "component": "interface", "status": "active", "cases": []}),
                encoding="utf-8",
            )
            with patch.object(verify_interface, "FIXTURES", path):
                with self.assertRaisesRegex(verify_interface.LexerFailure, "missing or repeated"):
                    verify_interface.fixtures()

    def test_observation_protocol_rejects_corrupt_envelopes_and_category_mismatch(self):
        err_case = next(c for c in verify_interface.fixtures() if c["id"] == "C1312")
        good_out = _err_outcome(2, 2, reason=1, line=1, column=1)
        good_json = _err_bytes("unsupported_feature", "E0002", reason=1, line=1, column=1)
        verify_interface.check_case_output(err_case, good_out, good_json)

        # Wrong category (malformed_format masquerading as unsupported_feature)
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface.check_case_output(
                err_case,
                _err_outcome(1, 1, reason=1, line=1, column=1),
                _err_bytes("malformed_format", "E0001", reason=1, line=1, column=1),
            )

        # Int masquerading as bool
        int_bool = _err_outcome(2, 2)
        int_bool["value"]["ok"] = 0
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface.check_case_output(err_case, int_bool, good_json)

        # Bool masquerading as int
        bool_int = _err_outcome(2, 2)
        bool_int["value"]["stage"] = False
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface.check_case_output(err_case, bool_int, good_json)

        # Non-empty issued resource effect
        bad_res = _err_outcome(2, 2)
        bad_res["issued"] = ["r0"]
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface.check_case_output(err_case, bad_res, good_json)

        # Extra top-level envelope key
        extra_env = _err_outcome(2, 2)
        extra_env["extra"] = 1
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface.check_case_output(err_case, extra_env, good_json)

        # Duplicate key in stdout JSON
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface._parse_driver_stdout('{"status":"returned","status":"returned"}', "dup-stdout")

        # Non-canonical JSON output (missing LF / unsorted keys)
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface.check_case_output(err_case, good_out, good_json[:-1])
        unsorted = b'{"status":"error","category":"unsupported_feature","code":"E0002","column":1,"line":1,"reason":1}\n'
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface.check_case_output(err_case, good_out, unsorted)

        # Bool masquerading as 0 in error payload line/column (False == 0 in Python)
        zero_out = _err_outcome(1, 1, reason=1, line=0, column=0)
        ctrl_case = {"id": "ctrl", "mode": "check", "expected": {"status": "error", "category": "malformed_format", "code": "E0001"}}
        bad_line = b'{"category":"malformed_format","code":"E0001","column":0,"line":false,"reason":1,"status":"error"}\n'
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface.check_case_output(ctrl_case, zero_out, bad_line)
        bad_col = b'{"category":"malformed_format","code":"E0001","column":false,"line":0,"reason":1,"status":"error"}\n'
        with self.assertRaises(verify_interface.LexerFailure):
            verify_interface.check_case_output(ctrl_case, zero_out, bad_col)


if __name__ == "__main__":
    unittest.main()

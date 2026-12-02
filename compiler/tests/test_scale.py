"""Ensure scale regressions cannot silently drop cases or accept wrong output."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compiler import verify_scale


class ScaleEvidenceTests(unittest.TestCase):
    def test_standalone_missing_tool_is_retained_incomplete_scoped_evidence(self):
        previous = os.environ.get("CC")
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "run"
            with contextlib.redirect_stdout(io.StringIO()):
                result = verify_scale.main(["--cappu", "missing-cappu", "--cc", "cappu-no-such-cc",
                                            "--output", str(directory)])
            self.assertEqual(result, 2)
            report = json.loads((directory / "report.json").read_text())
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(report["kind"], "tool_missing")
            self.assertEqual(report["profile"], "scoped")
            self.assertFalse(report["complete_acceptance"])
        self.assertEqual(os.environ.get("CC"), previous)

    def test_required_cases_cannot_be_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/"manifest.json"
            path.write_text(json.dumps({"schema": 1, "cases": []}), encoding="utf-8")
            with patch.object(verify_scale, "FIXTURES", path):
                with self.assertRaisesRegex(verify_scale.LexerFailure, "missing or repeated"):
                    verify_scale.fixtures()

    def test_wrong_order_or_type_counts_are_rejected(self):
        case = next(c for c in verify_scale.fixtures() if c["name"] == "mixed-order")
        value = dict(phase=0, code=0, byte_offset=0, functions=5, nodes=11, steps=12,
                     labels=0, order_ok=True, known_types=True, t0=0, t1=7, t2=0,
                     t3=0, t4=0, t5=0, t6=4)
        verify_scale.check(case, {"status": "returned", "value": value})
        for mutation in [{"order_ok": False}, {"t1": 8, "t6": 3}]:
            with self.subTest(mutation=mutation):
                with self.assertRaises(verify_scale.LexerFailure):
                    verify_scale.check(case, {"status": "returned", "value": {**value, **mutation}})


if __name__ == "__main__":
    unittest.main()

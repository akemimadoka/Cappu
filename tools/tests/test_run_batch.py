"""Tests for Recorder.run_batch and CAPPU-BATCH-CASE protocol parsing."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import verify


def _frame(idx, exit_code, stdout_bytes, stderr_bytes):
    header = f"CAPPU-BATCH-CASE {idx} {exit_code} {len(stdout_bytes)} {len(stderr_bytes)}\n".encode("ascii")
    return header + stdout_bytes + stderr_bytes


class ParseBatchRecordsTests(unittest.TestCase):
    def test_parses_binary_nul_non_utf8_and_fake_headers(self):
        fake = b"CAPPU-BATCH-CASE 99 0 1 1\n\x00\xff\xfe"
        raw = _frame(0, 0, fake, b"\x00err\xff") + _frame(1, 3, b"", b"trap")
        parsed = verify.parse_batch_records(raw, 2)
        self.assertEqual(parsed, [(0, fake, b"\x00err\xff"), (3, b"", b"trap")])

    def test_rejects_truncation_extra_out_of_order_and_corrupt_headers(self):
        bad_payloads = [
            ("unterminated_header", b"CAPPU-BATCH-CASE 0 0 1 0", 1),
            ("non_ascii_header", b"CAPPU-BATCH-CASE 0 0 1 0\xff\n", 1),
            ("malformed_header", b"BAD-HEADER 0 0 0 0\n", 1),
            ("negative_len", b"CAPPU-BATCH-CASE 0 0 -1 0\n", 1),
            ("out_of_order", _frame(1, 0, b"", b""), 1),
            ("exit_out_of_range", _frame(0, 256, b"", b""), 1),
            ("truncated_body", b"CAPPU-BATCH-CASE 0 0 5 0\nabc", 1),
            ("fewer_records", _frame(0, 0, b"a", b""), 2),
            ("extra_records", _frame(0, 0, b"a", b"") + _frame(1, 0, b"b", b""), 1),
            ("trailing_bytes", _frame(0, 0, b"a", b"") + b"junk", 1),
        ]
        for label, payload, expected_count in bad_payloads:
            with self.subTest(label=label):
                with self.assertRaises(verify.Failure) as raised:
                    verify.parse_batch_records(payload, expected_count)
                self.assertEqual(raised.exception.kind, "batch_protocol_error")
                self.assertTrue(raised.exception.incomplete)


class RecorderRunBatchTests(unittest.TestCase):
    def test_per_case_logs_expected_exit_and_timing_separation(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = verify.Recorder(Path(tmp) / "run", timeout=10, jobs=2)
            payload = (
                _frame(0, 0, b"ok-out", b"ok-err")
                + _frame(1, 3, b"trap-out", b"trap-err")
            )
            fake_proc = subprocess.CompletedProcess([], 0, stdout=payload, stderr=b"")
            with patch("verify.subprocess.run", return_value=fake_proc) as mock_run:
                outputs = rec.run_batch(
                    "cappu",
                    "prog.cappu",
                    [
                        (["--", "a"], {"expected": 0, "separate_stderr": True}),
                        (["--fuel", "1"], {"expected": 3, "separate_stderr": True}),
                    ],
                )
            self.assertEqual(mock_run.call_count, 1)
            self.assertEqual(outputs, ["ok-out", "trap-out"])
            self.assertEqual(len(rec.commands), 3)
            c0, c1, transport = rec.commands
            self.assertEqual(c0["status"], "passed")
            self.assertEqual(c0["exit"], 0)
            self.assertNotIn("seconds", c0)
            self.assertEqual(c0["batch_log"], transport["log"])
            self.assertEqual(c0["batch_index"], 0)
            self.assertEqual((rec.directory / c0["log"]).read_bytes(), b"ok-out")
            self.assertEqual((rec.directory / c0["stderr_log"]).read_bytes(), b"ok-err")
            self.assertEqual(c1["status"], "passed")
            self.assertEqual(c1["exit"], 3)
            self.assertNotIn("seconds", c1)
            self.assertEqual((rec.directory / c1["log"]).read_bytes(), b"trap-out")
            self.assertEqual((rec.directory / c1["stderr_log"]).read_bytes(), b"trap-err")
            self.assertTrue(transport["batch_transport"])
            self.assertEqual(transport["batch_cases"], 2)
            self.assertIsInstance(transport["seconds"], float)

    def test_transport_zero_still_fails_on_case_exit_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = verify.Recorder(Path(tmp) / "run", timeout=10, jobs=1)
            payload = (
                _frame(0, 0, b"ok", b"")
                + _frame(1, 1, b"", b"verification[decision_mismatch]: bad")
                + _frame(2, 0, b"ok2", b"")
            )
            fake_proc = subprocess.CompletedProcess([], 0, stdout=payload, stderr=b"")
            with patch("verify.subprocess.run", return_value=fake_proc):
                with self.assertRaises(verify.Failure) as raised:
                    rec.run_batch(
                        "cappu",
                        "prog.cappu",
                        [
                            ([], {"separate_stderr": True}),
                            (["--x"], {"kind": "execution_failure", "separate_stderr": True}),
                            ([], {"separate_stderr": True}),
                        ],
                    )
            self.assertEqual(raised.exception.kind, "decision_mismatch")
            self.assertFalse(raised.exception.incomplete)
            self.assertEqual([c["status"] for c in rec.commands[:3]], ["passed", "failed", "passed"])
            self.assertEqual(rec.commands[3]["status"], "passed")

    def test_tsv_unrepresentable_and_combined_stderr_fall_back_to_single_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = verify.Recorder(Path(tmp) / "run", timeout=10, jobs=1)
            seen_cmds = []

            def fake_run(cmd, **kwargs):
                seen_cmds.append(cmd)
                if cmd[1] == "run-batch":
                    return subprocess.CompletedProcess(cmd, 0, stdout=_frame(0, 0, b"batched", b""), stderr=b"")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"single:" + cmd[-1].encode("utf-8"), stderr=b"")

            with patch("verify.subprocess.run", side_effect=fake_run):
                outputs = rec.run_batch(
                    "cappu",
                    "prog.cappu",
                    [
                        (["--", "plain"], {"separate_stderr": True}),
                        (["--", "merged"], {"separate_stderr": False}),
                        (["--", "has\ttab"], {"separate_stderr": True}),
                        (["--", "has\nnewline"], {"separate_stderr": True}),
                        ([""], {"separate_stderr": True}),
                    ],
                )
            self.assertEqual(
                outputs,
                ["batched", "single:merged", "single:has\ttab", "single:has\nnewline", "single:"],
            )
            self.assertEqual(seen_cmds[0][1], "run-batch")
            self.assertEqual(seen_cmds[1], ["cappu", "run", "prog.cappu", "--", "merged"])
            self.assertEqual(seen_cmds[2], ["cappu", "run", "prog.cappu", "--", "has\ttab"])
            self.assertEqual(seen_cmds[3], ["cappu", "run", "prog.cappu", "--", "has\nnewline"])
            self.assertEqual(seen_cmds[4], ["cappu", "run", "prog.cappu", ""])

    def test_bytes_and_non_utf8_args_preserve_raw_argv_on_posix_and_reject_on_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec_posix = verify.Recorder(Path(tmp) / "posix", timeout=10, jobs=1)
            seen_argv = []

            def fake_posix_run(cmd, **kwargs):
                seen_argv.append(cmd)
                return subprocess.CompletedProcess(cmd, 0, stdout=b"ok", stderr=b"")

            with patch("verify.os.name", "posix"), patch("verify.subprocess.run", side_effect=fake_posix_run):
                outputs = rec_posix.run_batch(
                    "cappu",
                    "prog.cappu",
                    [
                        ([b"--", b"\xffraw"], {"separate_stderr": True}),
                        (["--", "\udcff"], {"separate_stderr": True}),
                    ],
                )
            self.assertEqual(outputs, ["ok", "ok"])
            self.assertEqual(seen_argv[0], ["cappu", "run", "prog.cappu", b"--", b"\xffraw"])
            self.assertEqual(seen_argv[1], ["cappu", "run", "prog.cappu", "--", "\udcff"])
            # Recorded commands remain JSON-serializable.
            json.dumps(rec_posix.commands)

            rec_nt = verify.Recorder(Path(tmp) / "nt", timeout=10, jobs=1)
            with patch("verify.os.name", "nt"):
                with self.assertRaises(ValueError):
                    rec_nt.run_batch("cappu", "prog.cappu", [([b"--", b"raw"], {"separate_stderr": True})])
                with self.assertRaises(ValueError):
                    rec_nt.run_batch("cappu", "prog.cappu", [(["--", "\udcff"], {"separate_stderr": True})])

    def test_transport_failure_does_not_retry_by_default_and_retries_only_when_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = verify.Recorder(Path(tmp) / "no-retry", timeout=5, jobs=1)
            with patch("verify.subprocess.run", side_effect=subprocess.TimeoutExpired(["cappu"], 10)) as mock_run:
                with self.assertRaises(verify.Failure) as raised:
                    rec.run_batch(
                        "cappu",
                        "prog.cappu",
                        [(["a"], {"separate_stderr": True}), (["b\tc"], {"separate_stderr": True})],
                    )
            self.assertEqual(raised.exception.kind, "timeout")
            self.assertTrue(raised.exception.incomplete)
            self.assertEqual(mock_run.call_count, 1)
            self.assertEqual(rec.commands[0]["status"], "incomplete")
            self.assertEqual(rec.commands[1]["status"], "not_run")
            self.assertEqual(rec.commands[2]["status"], "incomplete")

            rec2 = verify.Recorder(Path(tmp) / "with-retry", timeout=5, jobs=1)
            calls = []

            def timeout_then_single(cmd, **kwargs):
                calls.append(cmd)
                if cmd[1] == "run-batch":
                    raise subprocess.TimeoutExpired(cmd, 10)
                return subprocess.CompletedProcess(cmd, 0, stdout=b"retried:" + cmd[-1].encode("ascii"), stderr=b"")

            with patch("verify.subprocess.run", side_effect=timeout_then_single):
                outputs = rec2.run_batch(
                    "cappu",
                    "prog.cappu",
                    [(["a"], {"separate_stderr": True}), (["b"], {"separate_stderr": True})],
                    allow_retry=True,
                )
            self.assertEqual(outputs, ["retried:a", "retried:b"])
            # First batch attempt (2 incomplete cases + 1 incomplete transport) + 2 retried singles.
            self.assertEqual(len(rec2.commands), 5)
            self.assertEqual(rec2.commands[0]["status"], "incomplete")
            self.assertEqual(rec2.commands[2]["status"], "incomplete")
            self.assertEqual(rec2.commands[3]["status"], "passed")
            self.assertEqual(rec2.commands[4]["status"], "passed")

    def test_mismatched_cwd_or_env_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = verify.Recorder(Path(tmp) / "run", timeout=5, jobs=1)
            with self.assertRaises(ValueError):
                rec.run_batch("cappu", "prog.cappu", [([], {"cwd": Path(tmp)})], cwd=verify.ROOT)
            with self.assertRaises(ValueError):
                rec.run_batch("cappu", "prog.cappu", [([], {"env": {"A": "1"}})], env=None)

    def test_live_stage0_run_batch_matches_single_run(self):
        candidate = os.environ.get("CAPPU_STAGE0_BIN") or str(
            verify.ROOT / "build" / "stage0" / "release" / ("cappu.exe" if os.name == "nt" else "cappu")
        )
        binary = Path(candidate)
        if not binary.is_file():
            self.skipTest("Stage 0 release binary not built")
        probe = subprocess.run([str(binary), "run-batch"], capture_output=True, text=True)
        if "unknown" in (probe.stderr or "").lower():
            self.skipTest("Stage 0 binary predates run-batch")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prog = root / "prog.cappu"
            prog.write_text(
                "fn main() {\n"
                "    let mut v = vec_new::<u8>();\n"
                "    let _ = vec_try_push(&mut v, 69u8);\n"
                "    let _ = io_write_stderr(&v);\n"
                "}\n",
                encoding="utf-8",
            )
            rec_batch = verify.Recorder(root / "batch", timeout=30, jobs=1)
            rec_single = verify.Recorder(root / "single", timeout=30, jobs=1)
            cases = [
                ([], {"expected": 0, "separate_stderr": False}),
                ([], {"expected": 0, "separate_stderr": True}),
                (["--fuel", "1"], {"expected": 3, "separate_stderr": True}),
                (["--fuel", "bad"], {"expected": 2, "separate_stderr": True}),
            ]
            batch_out = rec_batch.run_batch(binary, prog, cases)
            single_out = [
                rec_single.run([binary, "run", prog, *args], **opts)
                for args, opts in cases
            ]
            self.assertEqual(batch_out, single_out)
            # Case 0 wrote stderr 'E' before returning JSON stdout; merged order is preserved.
            self.assertTrue(batch_out[0].startswith("E{"))
            # Case 1 batched with separate_stderr=True keeps stdout JSON and stderr 'E' exact.
            self.assertTrue(batch_out[1].startswith("{"))
            self.assertEqual((rec_batch.directory / rec_batch.commands[1]["stderr_log"]).read_bytes(), b"E")
            for i in range(len(cases)):
                self.assertEqual(
                    (rec_batch.directory / rec_batch.commands[i]["log"]).read_bytes(),
                    (rec_single.directory / rec_single.commands[i]["log"]).read_bytes(),
                )
                if cases[i][1].get("separate_stderr"):
                    self.assertEqual(
                        (rec_batch.directory / rec_batch.commands[i]["stderr_log"]).read_bytes(),
                        (rec_single.directory / rec_single.commands[i]["stderr_log"]).read_bytes(),
                    )

    def test_mixed_fallback_and_batch_preserves_exact_execution_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = verify.Recorder(Path(tmp) / "order", timeout=10, jobs=1)
            exec_order = []

            def fake_run(cmd, **kwargs):
                if cmd[1] == "run-batch":
                    lines = Path(cmd[3]).read_text(encoding="utf-8").splitlines()
                    exec_order.append(("batch", lines))
                    payload = b"".join(
                        _frame(i, 0, f"b:{line}".encode("utf-8"), b"")
                        for i, line in enumerate(lines)
                    )
                    return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr=b"")
                exec_order.append(("single", cmd[3:]))
                return subprocess.CompletedProcess(cmd, 0, stdout=f"s:{cmd[-1]}".encode("utf-8"), stderr=b"")

            with patch("verify.subprocess.run", side_effect=fake_run):
                outputs = rec.run_batch(
                    "cappu",
                    "prog.cappu",
                    [
                        (["--", "merged0"], {"separate_stderr": False}),
                        (["--", "b1"], {"separate_stderr": True}),
                        (["--", "b2"], {"separate_stderr": True}),
                        (["--", "has\ttab"], {"separate_stderr": True}),
                        (["--", "b3"], {"separate_stderr": True}),
                    ],
                )
            self.assertEqual(
                exec_order,
                [
                    ("single", ["--", "merged0"]),
                    ("batch", ["--\tb1", "--\tb2"]),
                    ("single", ["--", "has\ttab"]),
                    ("batch", ["--\tb3"]),
                ],
            )
            self.assertEqual(outputs, ["s:merged0", "b:--\tb1", "b:--\tb2", "s:has\ttab", "b:--\tb3"])

    def test_live_stage0_fallback_writes_file_read_by_subsequent_batch_case(self):
        candidate = os.environ.get("CAPPU_STAGE0_BIN") or str(
            verify.ROOT / "build" / "stage0" / "release" / ("cappu.exe" if os.name == "nt" else "cappu")
        )
        binary = Path(candidate)
        if not binary.is_file():
            self.skipTest("Stage 0 release binary not built")
        probe = subprocess.run([str(binary), "run-batch"], capture_output=True, text=True)
        if "unknown" in (probe.stderr or "").lower():
            self.skipTest("Stage 0 binary predates run-batch")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prog = root / "copy_io.cappu"
            prog.write_text(
                "fn main() -> u32 {\n"
                "    let mut buf = vec_new::<u8>();\n"
                "    let r = io_read_input(&mut buf);\n"
                "    if r != 0 {\n"
                "        return 42u32;\n"
                "    }\n"
                "    let w = io_write_output(&buf);\n"
                "    if w != 0 {\n"
                "        return 43u32;\n"
                "    }\n"
                "    return 0u32;\n"
                "}\n",
                encoding="utf-8",
            )
            seed = root / "seed.bin"
            seed.write_bytes(b"hello-order")
            mid_b = root / "mid_batch.bin"
            end_b = root / "end_batch.bin"
            mid_s = root / "mid_single.bin"
            end_s = root / "end_single.bin"

            rec_batch = verify.Recorder(root / "batch", timeout=30, jobs=1)
            rec_single = verify.Recorder(root / "single", timeout=30, jobs=1)
            # Case 0 falls back (tab arg), writes mid; Case 1 is batched, reads mid and writes end.
            # Case 2 falls back (separate_stderr=False), reads end and writes mid2; Case 3 batched reads mid2.
            mid2_b = root / "mid2_batch.bin"
            end2_b = root / "end2_batch.bin"
            mid2_s = root / "mid2_single.bin"
            end2_s = root / "end2_single.bin"

            batch_cases = [
                (["--input", seed, "--output", mid_b, "--", "tab\targ"], {"expected": 0, "separate_stderr": True}),
                (["--input", mid_b, "--output", end_b], {"expected": 0, "separate_stderr": True}),
                (["--input", end_b, "--output", mid2_b], {"expected": 0, "separate_stderr": False}),
                (["--input", mid2_b, "--output", end2_b], {"expected": 0, "separate_stderr": True}),
            ]
            single_cases = [
                (["--input", seed, "--output", mid_s, "--", "tab\targ"], {"expected": 0, "separate_stderr": True}),
                (["--input", mid_s, "--output", end_s], {"expected": 0, "separate_stderr": True}),
                (["--input", end_s, "--output", mid2_s], {"expected": 0, "separate_stderr": False}),
                (["--input", mid2_s, "--output", end2_s], {"expected": 0, "separate_stderr": True}),
            ]
            batch_out = rec_batch.run_batch(binary, prog, batch_cases)
            single_out = [
                rec_single.run([binary, "run", prog, *args], **opts)
                for args, opts in single_cases
            ]
            self.assertEqual(batch_out, single_out)
            self.assertEqual(end_b.read_bytes(), b"hello-order")
            self.assertEqual(end2_b.read_bytes(), b"hello-order")
            self.assertEqual(end2_s.read_bytes(), b"hello-order")


if __name__ == "__main__":
    unittest.main()

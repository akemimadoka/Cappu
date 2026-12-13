"""Query batching must not hide stderr or turn incomplete evidence green."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import verify
from compiler import verify_evaluation_plan as plan


def frame(index, output=b'{}', stderr=b'', code=0):
    return f'CAPPU-BATCH-CASE {index} {code} {len(output)} {len(stderr)}\n'.encode() + output + stderr


class EvaluationPlanBatchTests(unittest.TestCase):
    def test_query_arguments_fuel_and_individual_logs_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recorder = verify.Recorder(root / 'logs', timeout=10)
            recorder.run = None  # The success path must not retry individual VMs.
            inputs = [(root / 'first input.bin', 50), (root / 'second.bin', 1234)]
            process = subprocess.CompletedProcess([], 0, frame(0, b'first') + frame(1, b'second'), b'')
            with patch('verify.subprocess.run', return_value=process) as run:
                self.assertEqual(plan.vm_queries(recorder, 'cappu', 'query.toml', root, inputs), ['first', 'second'])
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.kwargs['cwd'], root)
            transport = recorder.commands[-1]
            self.assertEqual((recorder.directory / transport['cases_file']).read_text().splitlines(),
                             [f'--input\t{path}\t--fuel\t{fuel}' for path, fuel in inputs])
            for record, expected in zip(recorder.commands, (b'first', b'second')):
                self.assertEqual((recorder.directory / record['log']).read_bytes(), expected)
                self.assertNotIn('seconds', record)

    def test_valid_stdout_cannot_hide_stderr_from_a_later_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recorder = verify.Recorder(root / 'logs', timeout=10)
            process = subprocess.CompletedProcess([], 0, frame(0) + frame(1, stderr=b'unexpected diagnostic'), b'')
            with patch('verify.subprocess.run', return_value=process):
                with self.assertRaisesRegex(ValueError, 'unexpected VM query stderr'):
                    plan.vm_queries(recorder, 'cappu', 'query.toml', root, [(root / 'input.bin', 1)] * 2)

    def test_transport_and_case_failures_propagate_without_retry(self):
        for payload, kind, incomplete in [
            (frame(0)[:-1], 'batch_protocol_error', True),
            (frame(0, stderr=b'verification[fuel_exhausted]', code=3), 'fuel_exhausted', False),
        ]:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                recorder = verify.Recorder(root / 'logs', timeout=10)
                process = subprocess.CompletedProcess([], 0, payload, b'')
                with patch('verify.subprocess.run', return_value=process) as run:
                    with self.assertRaises(verify.Failure) as raised:
                        plan.vm_queries(recorder, 'cappu', 'query.toml', root, [(root / 'input.bin', 1)])
                self.assertEqual(raised.exception.kind, kind)
                self.assertEqual(raised.exception.incomplete, incomplete)
                self.assertEqual(run.call_count, 1)


if __name__ == '__main__':
    unittest.main()

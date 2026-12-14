"""Query batching must not hide stderr or turn incomplete evidence green."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import verify
from compiler import verify_query_batch as query


def frame(index, output=b'{}', stderr=b'', code=0):
    return f'CAPPU-BATCH-CASE {index} {code} {len(output)} {len(stderr)}\n'.encode() + output + stderr


class VMQueryBatchTests(unittest.TestCase):
    def test_query_arguments_fuel_and_individual_logs_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recorder = verify.Recorder(root / 'logs', timeout=10)
            recorder.run = None  # The success path must not retry individual VMs.
            inputs = [['--input', root / 'first input.bin', '--fuel', '50'],
                      ['--input', root / 'second.bin', '--fuel', '1234', '--heap-budget', '99']]
            process = subprocess.CompletedProcess([], 0, frame(0, b'first') + frame(1, b'second'), b'')
            with patch('verify.subprocess.run', return_value=process) as run:
                self.assertEqual(query.vm_queries(recorder, 'cappu', 'query.toml', root, inputs), ['first', 'second'])
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.kwargs['cwd'], root)
            transport = recorder.commands[-1]
            self.assertEqual((recorder.directory / transport['cases_file']).read_text().splitlines(),
                             ['\t'.join(map(str, args)) for args in inputs])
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
                    query.vm_queries(recorder, 'cappu', 'query.toml', root, [['--input', root / 'input.bin', '--fuel', '1']] * 2)

    def test_transport_and_case_failures_propagate_without_retry(self):
        for payload, kind, incomplete in [
            (frame(0)[:-1], 'batch_protocol_error', True),
            (frame(0, stderr=b'verification[fuel_exhausted]', code=3), 'fuel_exhausted', False),
            (frame(0, code=3), 'execution_failure', False),
        ]:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                recorder = verify.Recorder(root / 'logs', timeout=10)
                process = subprocess.CompletedProcess([], 0, payload, b'')
                with patch('verify.subprocess.run', return_value=process) as run:
                    with self.assertRaises(verify.Failure) as raised:
                        query.vm_queries(recorder, 'cappu', 'query.toml', root,
                                         [['--input', root / 'input.bin', '--fuel', '1']], kind='execution_failure')
                self.assertEqual(raised.exception.kind, kind)
                self.assertEqual(raised.exception.incomplete, incomplete)
                self.assertEqual(run.call_count, 1)


if __name__ == '__main__':
    unittest.main()

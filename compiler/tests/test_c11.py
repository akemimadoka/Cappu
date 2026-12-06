"""Protocol and fixed-template controls; no C compiler or Coq is needed."""

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compiler import verify_c11
from compiler.tools import pack_c11_templates as pack
from compiler.verify_lexer import LexerFailure


class C11Controls(unittest.TestCase):
    def test_reviewable_templates_and_packed_cappu_text_are_in_sync(self):
        self.assertEqual(pack.TARGET.read_text(encoding='utf-8'), pack.render())

    def test_stale_packed_text_is_a_failed_check(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'text.cappu'
            target.write_text('stale', encoding='utf-8')
            with patch.object(pack, 'TARGET', target), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    pack.main(['--check'])
                self.assertEqual(error.exception.code, 2)

    def test_driver_observation_rejects_type_changes_effects_and_lost_fields(self):
        good = verify_c11.observation()
        verify_c11.check_driver('control', json.dumps(good), 0, 0, None)
        variants = [{**good, 'issued': [0]}, {'status': 'returned', 'value': good['value']},
                    {**good, 'value': {**good['value'], 'stage': 0.0}},
                    {**good, 'value': {**good['value'], 'code': False}}]
        for actual in variants:
            with self.subTest(actual=actual), self.assertRaises(LexerFailure):
                verify_c11.check_driver('control', json.dumps(actual), 0, 0, None)

    def test_resource_exhaustion_cannot_be_reported_as_a_domain_trap(self):
        verify_c11.check_resource('control', 'input:1:1: error[E4004]: fuel\n')
        for output in ['input:1:1: error[E4010]: overflow\n',
                       'input:1:1: error[E4004]: fuel\nerror[E4004]: another\n',
                       '{"status":"returned"}\ninput:1:1: error[E4004]: fuel\n']:
            with self.subTest(output=output), self.assertRaises(LexerFailure):
                verify_c11.check_resource('control', output)

    def test_missing_tools_are_incomplete_scoped_and_restore_cc(self):
        previous = os.environ.get('CC')
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'run'
            with contextlib.redirect_stdout(io.StringIO()):
                status = verify_c11.main(['--cappu', 'missing-cappu', '--cc', 'cappu-no-such-cc',
                                          '--output', str(output)])
            report = json.loads((output / 'report.json').read_text())
            self.assertEqual(status, 2)
            self.assertEqual(report['status'], 'incomplete')
            self.assertFalse(report['complete_acceptance'])
            self.assertEqual(report['profile'], 'scoped')
            self.assertEqual(report['commands'], [])
        self.assertEqual(os.environ.get('CC'), previous)


if __name__ == '__main__':
    unittest.main()

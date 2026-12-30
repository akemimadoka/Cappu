"""Fixed expectations for the G5 vector storage gate."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from compiler import verify_vector_storage as v


class VectorStorageTests(unittest.TestCase):
    def test_exactly_one_outcome_and_source_positions(self):
        self.assertEqual(len(v.CASES), 56)
        self.assertFalse(v.VIEWS.keys() & v.ERRORS.keys())
        self.assertEqual(v.VIEWS.keys() | v.ERRORS.keys(), set(range(1, 57)))
        for i, src in enumerate(v.CASES, 1):
            out = v.expected(i, src.encode())['value']
            self.assertEqual(out['closed'], i in v.VIEWS)
            if i in v.ERRORS:
                error = out['error']['Some']
                self.assertEqual(error['position']['byte_offset'], src.index(v.ERRORS[i][2]))
                self.assertEqual(out['view'], {'None': True})
            else:
                self.assertTrue(out['view']['Some']['consistent'])

    def test_instance_keys_and_complete_capabilities(self):
        for i in (4, 47):
            self.assertTrue(v.VIEWS[i]['same'])
            self.assertEqual(v.VIEWS[i]['vectors'], 1)
        for i in (5, 6, 27, 46, 48):
            self.assertFalse(v.VIEWS[i]['same'])
            self.assertEqual(v.VIEWS[i]['vectors'], 2)
        self.assertEqual([v.VIEWS[i]['obligated'] for i in (27, 46, 47, 48)], [0, 2, 1, 1])

    def test_explicit_element_and_context_are_distinct(self):
        self.assertEqual([v.VIEWS[i]['vectors'] for i in (10, 11, 12, 13, 14, 15)], [2, 1, 1, 0, 2, 0])
        self.assertEqual(v.VIEWS[10]['explicit'], 3)
        self.assertEqual(v.VIEWS[13]['omitted'], 1)
        self.assertEqual(v.STAGE[13], 'E2012')
        self.assertEqual(v.VIEWS[15]['explicit'], 0)
        self.assertEqual(v.VIEWS[49]['nested'], 1)

    def test_drop_uses_storage_and_references_are_independent(self):
        self.assertEqual([v.VIEWS[i]['obligated'] for i in range(16, 22)], [0, 0, 1, 1, 2, 2])
        self.assertFalse(v.VIEWS[18]['drops'])
        self.assertTrue(v.VIEWS[19]['drops'])
        self.assertEqual(v.VIEWS[26]['obligated'], 2)
        self.assertEqual(v.ERRORS[29][:2], (4, 10))
        self.assertEqual(v.ERRORS[53][:2], (4, 10))
        self.assertIn(54, v.VIEWS)

    def test_failed_build_keeps_status_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = Mock(directory=Path(tmp))
            recorder.run.side_effect = RuntimeError('no build')
            data = {}
            with self.assertRaisesRegex(RuntimeError, 'no build'):
                v.accept(recorder, 'cappu', 'cc', data)
            self.assertEqual(data['status'], 'incomplete')
            self.assertFalse(data['vector_storage_verified'])
            self.assertFalse(data['f0_compilation_verified'])

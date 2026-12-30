"""Independent expectations for the G5 vector call gate."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from compiler import verify_vector_typing as v


class VectorTypingTests(unittest.TestCase):
    def test_exactly_one_outcome_and_source_positions(self):
        self.assertEqual(len(v.CASES), 100)
        self.assertEqual(len(set(v.CASES)), len(v.CASES))
        self.assertFalse(v.VIEWS.keys() & v.ERRORS.keys())
        self.assertEqual(v.VIEWS.keys() | v.ERRORS.keys(), set(range(1, 101)))
        for i, src in enumerate(v.CASES, 1):
            out = v.expected(i, src.encode())['value']
            if i in v.ERRORS:
                error = out['error']['Some']
                self.assertEqual(error['position']['byte_offset'], src.index(v.ERRORS[i][2]))
                self.assertEqual(out['view'], {'None': True})
            else:
                view = out['view']['Some']
                self.assertTrue(view['consistent'])
                self.assertLessEqual(view['inferred'], view['creates'])
                self.assertLessEqual(view['writes'], view['exclusive'])
                self.assertEqual(view['lengths'] + view['reads'] + view['writes'],
                                 view['shared'] + view['exclusive'])

    def test_typing_has_no_ownership_witness(self):
        self.assertEqual(v.STAGE.keys() & v.VIEWS.keys(), {61, 62, 63, 67, 72})
        self.assertEqual(v.ERRORS.keys() - v.STAGE.keys(), {57, 58})
        self.assertEqual([v.STAGE[i] for i in (61, 62, 63)], ['E2007', 'E3006', 'E3001'])
        self.assertEqual([v.ERRORS[i][:2] for i in (57, 58)], [(5, 10)] * 2)

    def test_inference_copy_and_shadowing(self):
        for i in (41, 76, 99):
            self.assertEqual(v.ERRORS[i], (5, 20, 'vec_new'))
        for i in (52, 53, 54, 55):
            self.assertEqual(v.ERRORS[i][:2], (5, 21))
        self.assertEqual(v.VIEWS[34], v.view())
        self.assertEqual(v.VIEWS[35]['creates'], 1)
        self.assertEqual(v.ERRORS[69], (5, 8, 'vec_len'))
        self.assertEqual(v.VIEWS[85]['inferred'], 1)

    def test_failed_build_keeps_status_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = Mock(directory=Path(tmp))
            recorder.run.side_effect = RuntimeError('no build')
            data = {}
            with self.assertRaisesRegex(RuntimeError, 'no build'):
                v.accept(recorder, 'cappu', 'cc', data)
            self.assertEqual(data['status'], 'incomplete')
            self.assertFalse(data['vector_typing_verified'])
            self.assertFalse(data['f0_compilation_verified'])

"""The vector-binding observer verifies names and links before typing."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from compiler import verify_vector_binding as v


class VectorBindingTests(unittest.TestCase):
    def test_packets_and_diagnostics(self):
        self.assertEqual(len(v.CASES), 45)
        for i, case in enumerate(v.CASES, 1):
            with self.subTest(i=i):
                src, marker, want, _ = case
                data = v.payload(case)
                self.assertEqual(src.encode(), data[2:])
                at = int.from_bytes(data[:2], 'little')
                self.assertTrue(data[2 + at:].startswith(marker.encode()))
                result = v.expected(case)
                v.check(str(i), case, json.dumps(result))
                if isinstance(want, tuple):
                    self.assertEqual(result['value']['error']['Some']['position']['byte_offset'], at)
                    self.assertEqual(result['value']['view'], {'None': True})

    def test_operation_shapes_and_shadowing(self):
        views = [case[2] for case in v.CASES if isinstance(case[2], dict)]
        self.assertEqual({(x['operation'], x['arity']) for x in views if x['operation']},
                         {(1, 0), (2, 1), (3, 2), (4, 1), (5, 2), (6, 3)})
        for _, _, x, _ in v.CASES[16:19]:
            self.assertEqual((x['ordinary'], x['calls']), (1, 0))
        self.assertEqual([x[2] for x in v.CASES[19:21]], [(3, 5)] * 2)
        self.assertEqual([x[2] for x in v.CASES[21:29]], [(3, 15)] * 8)
        self.assertEqual([x[2]['identity'] for x in v.CASES[38:40]], [3, 1])
        self.assertFalse(v.CASES[40][2]['explicit'])

    def test_corrupt_link_or_lost_diagnostic_is_rejected(self):
        case = v.CASES[0]
        for key, value in [('operation', 2), ('calls', 2), ('ordinary', 1), ('arity', 1),
                           ('identity', 0), ('kind', 1), ('explicit', False),
                           ('same_element', False), ('consistent', False)]:
            with self.subTest(key=key):
                result = v.expected(case)
                result['value']['view']['Some'] = dict(case[2], **{key: value})
                with self.assertRaises(v.protocol.ReferenceFailure):
                    v.check(key, case, json.dumps(result))
        with self.assertRaises(v.protocol.ReferenceFailure):
            v.check('callee', v.CASES[19], json.dumps(v.expected(case)))

    def test_failed_build_does_not_claim_binding(self):
        with tempfile.TemporaryDirectory() as root:
            recorder = Mock(directory=Path(root))
            recorder.run.side_effect = RuntimeError('build failed')
            result = {}
            with self.assertRaisesRegex(RuntimeError, 'build failed'):
                v.accept(recorder, 'cappu', 'cc', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertFalse(result['vector_calls_bound'])
            self.assertFalse(result['f0_compilation_verified'])

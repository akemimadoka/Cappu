"""The F0 reference execution observer must stay tied to the frozen priors and the Checked refusals."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_native as v


class NativeReferences(unittest.TestCase):
    def test_driver_uses_reference_entry(self):
        text = v.driver()
        self.assertIn('clean::analyze_references(lowered, 64, &lowered_grants)', text)
        self.assertNotIn('clean::analyze_inflight', text)

    def test_cases_cover_priors(self):
        cases = {c['id']: c for c in v.execution.fixtures()}
        self.assertEqual([cases[c]['expected']['status'] for c in v.STATIC], ['rejected'] * 3)
        self.assertTrue(all(cases[c]['expected']['status'] in ('returned', 'trapped') for c in v.RUN))
        self.assertTrue(set(v.VM) <= set(v.RUN))

    def test_grants_follow_bindings(self):
        case = {c['id']: c for c in v.execution.fixtures()}['C5105']
        payload = v.encode(case)
        self.assertEqual(payload[0], 2)
        self.assertEqual(payload[1:11], bytes([0, 0, 0, 0, 1, 1, 0, 0, 0, 2]))
        self.assertEqual(len(payload), 321 + len(case['source'].encode()))

    def test_static_refusal_matches_checked_prior(self):
        case = {c['id']: c for c in v.execution.fixtures()}['C5112']
        expected = v.static_outcome(case)
        self.assertEqual(expected['stage'], 4)
        self.assertEqual(expected['code'], 2)
        self.assertEqual(expected['position']['Some']['column'], 164)

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['reference_native_verified'], False)


if __name__ == '__main__':
    unittest.main()

"""The G3b native observer must stay tied to its frozen Stage 0 priors and original function IDs."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_generic_native as v


class NativeGenerics(unittest.TestCase):
    def cases(self):
        return {c['id']: c for c in v.fixtures()}

    def test_outcomes_cover_runs_and_refusals(self):
        statuses = [c['expected']['status'] for c in v.fixtures()]
        self.assertEqual(statuses.count('rejected'), 15)
        self.assertTrue(set(v.VM) <= set(self.cases()))

    def test_reference_priors_keep_frozen_sources(self):
        import json
        priors = json.loads((v.ROOT / 'compiler/fixtures/generics/combinations.json').read_text(encoding='utf-8'))
        cases = self.cases()
        for current, prior in zip(range(43, 49), (5, 6, 7, 9, 10, 11)):
            self.assertEqual(cases[f'GN-{current:02d}']['source'], priors['cases'][prior - 1]['source'])

    def test_grants_count_generic_definitions(self):
        case = self.cases()['GN-06']
        self.assertEqual(v.function_names(case['source'])[:3], ['relay', 'issue', 'release'])
        payload = v.encode(case)
        self.assertEqual(payload[0], 2)
        self.assertEqual(payload[1:11], bytes([1, 0, 0, 0, 1, 2, 0, 0, 0, 2]))
        self.assertEqual(len(payload), v.HEADER + len(case['source'].encode()))

    def test_refusal_keeps_original_position(self):
        expected = v.refusal(self.cases()['GN-12'])
        self.assertEqual((expected['stage'], expected['code']), (4, 1))
        self.assertEqual(expected['position']['Some'], dict(byte_offset=230, line=1, column=231))

    def test_changed_grants_are_rejected(self):
        doc = v.json.loads(v.FIXTURES.read_text(encoding='utf-8'))
        doc['cases'][4]['grants'][0]['function'] += 1
        with self.assertRaises(v.protocol.ReferenceFailure):
            v.validate(doc)

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['generic_native_verified'], False)


if __name__ == '__main__':
    unittest.main()

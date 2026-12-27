"""The A4c-R4a local reference observer must stay tied to its frozen Stage 0 priors."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_local_references as v


class LocalReferences(unittest.TestCase):
    def doc(self):
        return json.loads(v.FIXTURES.read_text(encoding='utf-8'))

    def test_outcomes_cover_runs_and_borrow_refusals(self):
        cases = v.fixtures()
        codes = [c['expected']['stage0']['code'] for c in cases if c['expected']['status'] == 'rejected']
        self.assertGreaterEqual(sum(c['expected']['status'] == 'ok' for c in cases), 30)
        self.assertGreaterEqual(codes.count('E3006'), 24)
        self.assertGreaterEqual(codes.count('E3001'), 2)

    def test_match_tail_priors(self):
        cases = v.match_tails()
        self.assertEqual(len(cases), 55)
        self.assertTrue(all('match o' in c['source'] for c in cases))
        rejected = {c['id']: c['expected']['stage0']['code'] for c in cases
                    if c['expected']['status'] == 'rejected'}
        self.assertEqual(rejected['MT-14'], 'E3001')
        self.assertEqual({key for key, code in rejected.items() if key <= 'MT-20' and code == 'E3006'},
                         {'MT-01', 'MT-02', 'MT-03', 'MT-04', 'MT-07', 'MT-08', 'MT-09',
                          'MT-11', 'MT-13', 'MT-16'})
        self.assertNotIn('MT-12', rejected)
        self.assertNotIn('MT-20', rejected)

    def test_later_match_arguments_keep_only_live_loans(self):
        cases = v.match_tails()[20:]
        self.assertTrue(all('two(' in c['source'] for c in cases))
        for c in cases:
            if c['expected']['status'] == 'rejected':
                self.assertEqual(c['expected']['stage0']['code'], 'E3006')
        accepted = {c['id'] for c in cases if c['expected']['status'] == 'ok'}
        self.assertEqual(accepted, {
            'MT-23', 'MT-26', 'MT-31', 'MT-32', 'MT-34', 'MT-36', 'MT-39',
            'MT-41', 'MT-43', 'MT-45', 'MT-46', 'MT-50', 'MT-51', 'MT-55',
        })

    def test_borrow_refusal_must_match_stage0_position(self):
        doc = self.doc()
        case = next(c for c in doc['cases'] if c['expected']['status'] == 'rejected'
                    and c['expected']['stage0']['code'] == 'E3006')
        case['expected']['f0']['column'] += 1
        with self.assertRaises(v.native.protocol.ReferenceFailure):
            v.validate(doc)

    def test_ids_stay_in_order(self):
        doc = self.doc()
        doc['cases'] = [copy.deepcopy(doc['cases'][1]), *doc['cases'][1:]]
        with self.assertRaises(v.native.protocol.ReferenceFailure):
            v.validate(doc)

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['local_references_verified'], False)


if __name__ == '__main__':
    unittest.main()

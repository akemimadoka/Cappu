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
        self.assertEqual(len(cases), 71)
        self.assertTrue(all('match o' in c['source'] for c in cases[:55]))
        rejected = {c['id']: c['expected']['stage0']['code'] for c in cases
                    if c['expected']['status'] == 'rejected'}
        self.assertEqual(rejected['MT-14'], 'E3001')
        self.assertEqual({key for key, code in rejected.items() if key <= 'MT-20' and code == 'E3006'},
                         {'MT-01', 'MT-02', 'MT-03', 'MT-04', 'MT-07', 'MT-08', 'MT-09',
                          'MT-11', 'MT-13', 'MT-16'})
        self.assertNotIn('MT-12', rejected)
        self.assertNotIn('MT-20', rejected)

    def test_later_match_arguments_keep_only_live_loans(self):
        cases = v.match_tails()[20:55]
        self.assertTrue(all('two(' in c['source'] for c in cases))
        for c in cases:
            if c['expected']['status'] == 'rejected':
                self.assertEqual(c['expected']['stage0']['code'], 'E3006')
        accepted = {c['id'] for c in cases if c['expected']['status'] == 'ok'}
        self.assertEqual(accepted, {
            'MT-23', 'MT-26', 'MT-31', 'MT-32', 'MT-34', 'MT-36', 'MT-39',
            'MT-41', 'MT-43', 'MT-45', 'MT-46', 'MT-50', 'MT-51', 'MT-55',
        })

    def test_returning_arm_preserves_only_inner_call_loans(self):
        cases = v.match_tails()[55:]
        self.assertTrue(all('rp(&p, match mk(' in c['source'] for c in cases))
        values = {c['id']: c['expected']['output']['value'] for c in cases
                  if c['expected']['status'] == 'ok'}
        self.assertEqual(values, {
            'MT-56': 1, 'MT-57': 9, 'MT-58': 1, 'MT-59': 1, 'MT-64': 4,
            'MT-65': 5, 'MT-67': 8, 'MT-69': 2, 'MT-71': 9,
        })
        for c in cases:
            if c['id'] not in values:
                self.assertEqual(c['expected']['stage0']['code'], 'E3006')
        self.assertTrue({'MT-56', 'MT-62', 'MT-63', 'MT-67'}.issubset(v.TAIL_VM))

    def test_outer_reference_priors(self):
        cases = v.outer_references()
        self.assertEqual(len(cases), 28)
        rejected = {c['id']: c['expected']['stage0']['code'] for c in cases
                    if c['expected']['status'] == 'rejected'}
        self.assertEqual({key for key, code in rejected.items() if code == 'E3001'}, {'OR-11', 'OR-12'})
        self.assertEqual({key for key, code in rejected.items() if code == 'E3006'}, {
            'OR-06', 'OR-07', 'OR-09', 'OR-14', 'OR-15', 'OR-17', 'OR-18', 'OR-20', 'OR-21',
            'OR-23', 'OR-26', 'OR-27'})

    def test_match_operand_contexts(self):
        cases = v.operand_contexts()
        self.assertEqual(len(cases), 49)
        refusals, hosts = set(), set()
        for case in cases:
            expected = case['expected']
            if expected['status'] == 'rejected':
                d = expected['stage0']
                if d['code'] == 'E3001':
                    hosts.add(case['id'])
                    continue
                self.assertEqual(d['code'], 'E2003')
                self.assertTrue(case['source'].splitlines()[d['line'] - 1][d['column'] - 1:].startswith('match '))
                refusals.add(case['id'])
        self.assertEqual(len(refusals), 20)
        self.assertEqual(hosts, {'MC-47', 'MC-48', 'MC-49'})
        self.assertTrue({'MC-01', 'MC-02', 'MC-05', 'MC-12', 'MC-18', 'MC-30',
                         'MC-37', 'MC-40', 'MC-42', 'MC-43'} <= refusals)
        self.assertTrue({'MC-03', 'MC-04', 'MC-06', 'MC-13', 'MC-14', 'MC-31', 'MC-32', 'MC-33', 'MC-34',
                         'MC-35', 'MC-36', 'MC-38', 'MC-39', 'MC-41'}.isdisjoint(refusals))
        cases[0]['expected']['f0']['column'] += 1
        with self.assertRaises(v.native.protocol.ReferenceFailure):
            v.parity(cases, {'E2003': 9}, {}, v.CONTEXT_VM, 'match_operand_context_mismatch')

    def test_nested_match_tail_constraints(self):
        cases = v.nested_tails()
        self.assertEqual(len(cases), 36)
        errors = {}
        for case in cases:
            expected = case['expected']
            if expected['status'] == 'rejected':
                f0 = expected['f0']
                where = case['source'].splitlines()[f0['line'] - 1][f0['column'] - 1:]
                errors[case['id']] = expected['stage0']['code']
                if f0['code'] == 9:
                    self.assertTrue(where.startswith('match '))
                else:
                    self.assertTrue(where.startswith(('Left(v)', 'Right(w)', 'Left(_)')))
        self.assertEqual({k for k, code in errors.items() if code == 'E2003'}, {'NC-11', 'NC-12', 'NC-14'})
        self.assertEqual({k for k, code in errors.items() if code == 'E2005'}, {'NC-08'})
        self.assertEqual({k for k, code in errors.items() if code == 'E2001'},
                         {'NC-05', 'NC-06', 'NC-07', 'NC-16', 'NC-18', 'NC-19',
                          'NC-21', 'NC-26', 'NC-29', 'NC-30', 'NC-31', 'NC-32', 'NC-33', 'NC-35'})
        self.assertEqual(len(errors), 18)
        # Removing the type conflict must not make a dead tail executable.
        for name, result in [('NC-25', 2), ('NC-34', 1), ('NC-36', 0)]:
            case = next(c for c in cases if c['id'] == name)
            self.assertEqual(case['expected']['output']['value'], result)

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

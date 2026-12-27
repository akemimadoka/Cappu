"""Checks for the independent A6 single-file matrix."""
from copy import deepcopy
import unittest

from compiler import verify_project_singles as v


class ProjectSingles(unittest.TestCase):
    def test_unchanged_inputs_and_ticket_ledger(self):
        cases = v.fixtures()
        self.assertEqual(len(cases), len({c['id'] for c in cases}))
        priors = v.priors.fixtures()['cases']
        for case, prior in zip(cases[:9], priors, strict=True):
            self.assertEqual((case['id'], case['source']), (prior['id'], prior['single']))
            self.assertEqual(bool(case['grants']), prior['provider'] == 'ticket')
        self.assertEqual(cases[2]['expected']['output']['consumed'], [1, 0])
        self.assertEqual(cases[7]['expected']['stage0']['code'], 'E3002')
        self.assertEqual(cases[8]['expected']['stage0']['code'], 'E3001')

    def test_lexical_scope_and_resolved_identity(self):
        cases = {c['id']: c for c in v.fixtures()}
        for name in ('unmarked', 'after', 'dead', 'loop', 'else', 'sibling', 'next-function'):
            case = cases[name]
            self.assertEqual(case['expected']['stage0']['code'], 'E1014')
            refusal = v.native.refusal(case)
            self.assertEqual((refusal['stage'], refusal['code']), (4, 22))
            pos = refusal['position']['Some']['byte_offset']
            self.assertTrue(case['source'][pos:].startswith(('raw(', 'issue_raw(', 'release_raw(')))
        self.assertEqual(cases['shadow']['expected']['stage0']['code'], 'E2001')

    def test_extern_reference_parameter_precedes_host_grant_checks(self):
        cases = {c['id']: c for c in v.fixtures()}
        for i in range(4852, 4857):
            case = cases[f'C{i}']
            self.assertEqual(case['expected']['stage0']['code'], 'E0002')
            refusal = v.native.refusal(case)
            self.assertEqual((refusal['stage'], refusal['code']), (4, 10))
            pos = refusal['position']['Some']['byte_offset']
            self.assertTrue(case['source'][pos:].startswith('x:'))
        self.assertEqual(cases['source-reference']['expected']['status'], 'ok')

    def test_marker_tables_cannot_lose_or_retarget_an_unsafe_site(self):
        raw = [9] + [[] for _ in range(23)]
        raw[6] = [[[1, 7, 13], 0]]
        raw[-2:] = [[[0, 0]], [[1, 58], [3, 47]]]
        v.check_markers(raw)
        for index, value in [(0, 8), (6, []), (-2, [[1, 0]]), (-1, [[1, 58]]),
                             (-1, [[True, 58], [3, 47]])]:
            bad = deepcopy(raw)
            bad[index] = value
            with self.assertRaises(v.protocol.ReferenceFailure):
                v.check_markers(bad)

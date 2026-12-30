"""The G5 native observer keeps runs, traps, refusals and F0 boundaries apart."""
import copy
import json
import unittest

from compiler import verify_instance_native as v


class InstanceNative(unittest.TestCase):
    def test_outcome_matrix(self):
        cases = {c['id']: c for c in v.fixtures()}
        statuses = [c['expected']['status'] for c in cases.values()]
        self.assertEqual({s: statuses.count(s) for s in set(statuses)},
                         {'ok': 28, 'trapped': 4, 'rejected': 5, 'unsupported': 5})
        self.assertTrue(set(v.VM) <= set(cases))
        # Cleanup evidence needs observable destructor events.
        events = {i: len(cases[i]['expected']['output']['consumed']) for i in ('IN-35', 'IN-36', 'IN-37', 'IN-38')}
        self.assertEqual(events, {'IN-35': 5, 'IN-36': 4, 'IN-37': 4, 'IN-38': 2})

    def test_incomplete_priors_are_rejected(self):
        doc = json.loads(v.FIXTURES.read_text(encoding='utf-8'))
        for cid, field in [('IN-09', 'column'), ('IN-26', 'f0'), ('IN-20', 'stage0'), ('IN-01', 'output')]:
            with self.subTest(case=cid):
                changed = copy.deepcopy(doc)
                del next(c for c in changed['cases'] if c['id'] == cid)['expected'][field]
                with self.assertRaises(v.native.protocol.ReferenceFailure):
                    v.validate(changed)

    def test_a_boundary_is_not_a_semantic_error(self):
        doc = json.loads(v.FIXTURES.read_text(encoding='utf-8'))
        next(c for c in doc['cases'] if c['id'] == 'IN-26')['expected']['f0']['code'] = 9
        with self.assertRaises(v.native.protocol.ReferenceFailure):
            v.validate(doc)

    def test_trap_site_must_match(self):
        prior = next(c for c in v.fixtures() if c['id'] == 'IN-12')['expected']
        site = f"input:{prior['line']}:{prior['column']}: error[{prior['code']}]: integer domain error"
        v.native.check_trap('IN-12', site, prior)
        for changed in (site.replace(f":{prior['column']}:", ':1:'), site.replace('E4010', 'E4004'), ''):
            with self.assertRaises(v.native.protocol.ReferenceFailure):
                v.native.check_trap('IN-12', changed, prior)


if __name__ == '__main__':
    unittest.main()

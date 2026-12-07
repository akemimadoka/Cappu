"""Tag evidence is tied to full current objects and to each boolean outcome."""
import json
import unittest

from compiler import verify_tagged_refinements as tags


class TaggedRefinementsTests(unittest.TestCase):
    def test_true_false_symmetric_signed_and_other_roots(self):
        cases, _ = tags.fixtures()
        for i in (0, 1, 2, 3, 4, 5, 6):
            self.assertEqual([q['members'] for q in cases[i]['expected']['state']['queries']], [1, 2])
        for i in (9, 10, 13, 23, 43):
            self.assertEqual(cases[i]['expected']['state']['error']['code'], 11)
        self.assertEqual([q['path'] for q in cases[12]['queries']], [[4, 3], [5, 3]])
        self.assertEqual([q['members'] for q in cases[12]['expected']['state']['queries']], [1, 3])

    def test_partial_object_does_not_create_a_new_proof_or_unreachable_edge(self):
        cases, _ = tags.fixtures()
        self.assertEqual(cases[17]['expected']['state']['error']['code'], 1)
        self.assertEqual(cases[18]['expected']['state']['error']['code'], 11)
        self.assertEqual(cases[19]['expected']['state']['error']['code'], 11)
        self.assertEqual(cases[19]['scope'], 'implemented')
        dead, live = cases[16]['expected']['state']['queries']
        self.assertFalse(dead['reachable']); self.assertEqual(dead['members'], 0)
        self.assertTrue(live['reachable']); self.assertEqual(live['members'], 3)

    def test_join_and_rhs_transfer_preserve_conditional_initialization(self):
        cases, _ = tags.fixtures()
        join = cases[15]['expected']['state']['queries']
        self.assertEqual([q['members'] for q in join], [1, 2, 3, 0])
        self.assertEqual((join[3]['initialized'], join[3]['present']), (1, 1))
        taken, mixed = cases[36]['expected']['state']['queries']
        self.assertEqual((taken['initialized'], taken['selection'], taken['members']), (0, 0, 0))
        self.assertEqual((mixed['initialized'], mixed['present'], mixed['selection'], mixed['members']), (1, 2, 1, 2))

    def test_loop_false_exit_and_normal_termination_are_separate(self):
        cases, _ = tags.fixtures()
        self.assertEqual([q['members'] for q in cases[38]['expected']['state']['queries']], [1, 2])
        self.assertEqual([q['reachable'] for q in cases[41]['expected']['state']['queries']], [True, False, False])
        self.assertEqual(cases[45]['expected']['checked']['phase'], 0)
        self.assertEqual(cases[45]['scope'], 'implemented-seed-conservative-E3002')
        self.assertEqual(cases[45]['seed_exit'], 1)
        self.assertNotIn('error', cases[45]['expected']['state'])

    def test_wide_composition_keeps_original_budget_and_high_member(self):
        _, probes = tags.fixtures()
        self.assertEqual(probes[1]['fuel'], 100000000)
        self.assertEqual(probes[1]['source'].split('fn read')[1].count('||'), 68)
        for case in probes:
            expected = tags.states.expected_probe(tags.state_case(case))
            self.assertEqual(expected['value']['count'], 70)
            self.assertIs(expected['value']['high'], True)
            bad = expected.copy(); bad['value'] = dict(expected['value'], high=1)
            with self.assertRaises(ValueError): tags.check_state(case, json.dumps(bad), True)


if __name__ == '__main__':
    unittest.main()

"""Checked consumer observations retain real aliases and conditional state."""
import json
import unittest

from compiler import verify_resource_flow as flow
from compiler import verify_resource_handoff as handoff
from compiler import verify_scalar_reference as protocol


class HandoffTests(unittest.TestCase):
    def test_frozen_consumption_matrix(self):
        cases = handoff.fixtures()
        self.assertEqual(len(cases), 20)
        self.assertEqual(sum(len(c['queries']) for c in cases[:13]), 78)
        self.assertEqual(sum('error' in c['expected'] for c in cases), 2)

    def test_real_alias_and_different_root_cannot_be_confused(self):
        for case in handoff.fixtures()[2:4]:
            value = flow.expected_value(case)
            flow.check(case, json.dumps(protocol.returned(value)))
            index = next(i for i, q in enumerate(case['queries']) if q['kind'] == 8)
            value[f'q{index}']['flag'] = not value[f'q{index}']['flag']
            with self.assertRaises(ValueError):
                flow.check(case, json.dumps(protocol.returned(value)))

    def test_partial_and_unreachable_observations_are_exact(self):
        for index in (6, 8, 9):
            case = handoff.fixtures()[index]
            query = next(i for i, q in enumerate(case['queries']) if q['kind'] == 9)
            for replacement in (False, 0.0, 2):
                bad = flow.expected_value(case)
                bad[f'q{query}']['d'] = replacement
                with self.assertRaises(ValueError):
                    flow.check(case, json.dumps(protocol.returned(bad)))

    def test_function_state_ranges_and_foreign_cell_are_not_interchangeable(self):
        for case in handoff.fixtures()[13:]:
            value = flow.expected_value(case)
            flow.check(case, json.dumps(protocol.returned(value)))
            for index, query in enumerate(case['queries']):
                if query['kind'] in (18, 19):
                    bad = flow.expected_value(case)
                    bad[f'q{index}']['found'] = not bad[f'q{index}']['found']
                    with self.assertRaises(ValueError):
                        flow.check(case, json.dumps(protocol.returned(bad)))

    def test_scale_oracles_preserve_source_and_linear_state_counts(self):
        cases = handoff.scale_cases()
        for case, count in zip(cases, (1, 120, 300)):
            self.assertEqual(flow.encode(case)[flow.HEADER:], case['source'].encode())
            self.assertEqual(case['expected']['queries'][0]['b'], 13*count)
            self.assertEqual(case['expected']['queries'][1]['b'], 130*count)
            self.assertEqual(case['fuel'], 2000000000)


if __name__ == '__main__':
    unittest.main()

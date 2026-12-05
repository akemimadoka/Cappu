"""Checked consumer observations retain real aliases and conditional state."""
import json
import unittest

from compiler import verify_resource_flow as flow
from compiler import verify_resource_handoff as handoff
from compiler import verify_scalar_reference as protocol


class HandoffTests(unittest.TestCase):
    def test_frozen_consumption_matrix(self):
        cases = handoff.fixtures()
        self.assertEqual(len(cases), 13)
        self.assertEqual(sum(len(c['queries']) for c in cases), 78)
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


if __name__ == '__main__':
    unittest.main()

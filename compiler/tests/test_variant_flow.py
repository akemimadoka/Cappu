"""Checked unions must preserve obligations and expose the right path arena."""
import copy
import json
import unittest

from compiler import verify_resource_flow as flow
from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_flow as union


class VariantFlowTests(unittest.TestCase):
    def test_fresh_return_closes_only_the_recorded_output_boundary(self):
        rows = union.fixtures()
        self.assertEqual(len(rows), 33)
        fresh_return = rows[29]
        self.assertEqual(fresh_return['seed_exit'], 0)
        self.assertEqual(fresh_return['expected'], {'queries': []})
        for index in (28, 30):
            self.assertEqual(rows[index]['expected']['error']['phase'], 7)
            self.assertEqual(rows[index]['expected']['error']['code'], 10)

    def test_old_payload_obligations_are_not_silently_dropped(self):
        for index in (6, 7, 10, 11, 14, 23, 25):
            case = union.fixtures()[index]
            self.assertEqual(case['expected']['error']['code'], 2)
            raw = protocol.returned(flow.expected_value(case))
            raw['value']['error'] = {'None': True}
            with self.assertRaises(ValueError):
                flow.check(case, json.dumps(raw))

    def test_nested_checked_consumer_observes_real_field_path(self):
        case = union.fixtures()[22]
        self.assertEqual([q['kind'] for q in case['queries']], [10, 10])
        raw = protocol.returned(flow.expected_value(case))
        self.assertEqual([raw['value'][f'q{i}']['d'] for i in range(2)], [3, 3])
        for value in (2, 3.0, True):
            bad = copy.deepcopy(raw)
            bad['value']['q0']['d'] = value
            with self.assertRaises(ValueError):
                flow.check(case, json.dumps(bad))

    def test_rigid_identity_and_consumption_errors_remain_distinct(self):
        rows = union.fixtures()
        self.assertEqual([rows[i]['expected']['error']['code'] for i in (17, 18, 20, 21)], [4, 3, 4, 6])
        for index in (17, 18, 20, 21):
            case = rows[index]
            raw = protocol.returned(flow.expected_value(case))
            raw['value']['error']['Some']['code'] = 1
            with self.assertRaises(ValueError):
                flow.check(case, json.dumps(raw))


if __name__ == '__main__':
    unittest.main()

"""Consumer controls for conditional outputs and retained identity boundaries."""
import copy
import json
import unittest

from compiler import verify_resource_flow as flow
from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_outputs as outputs


class VariantOutputTests(unittest.TestCase):
    def test_only_multi_member_ancestors_make_output_conditional(self):
        rows = outputs.fixtures()
        self.assertEqual(len(rows), 32)
        for index, conditional, depth in ((0, True, 1), (4, False, 1), (7, True, 2),
                                           (8, True, 2), (9, False, 2), (25, False, 0)):
            case = rows[index]
            value = flow.expected_value(case)
            self.assertEqual((value['q0']['flag'], value['q0']['d']), (conditional, depth))
            bad = copy.deepcopy(value)
            bad['q0']['flag'] = not conditional
            with self.assertRaises(ValueError):
                flow.check(case, json.dumps(protocol.returned(bad)))

    def test_mixed_result_keeps_ordinary_route_and_conditional_leaf_distinct(self):
        for index in (11, 12):
            case = outputs.fixtures()[index]
            value = flow.expected_value(case)
            self.assertEqual([value[f'q{i}']['flag'] for i in range(2)], [False, True])
            self.assertEqual([value[f'q{i}']['d'] for i in range(2)], [1, 2])
            for replacement in (0, 1.0, False):
                bad = copy.deepcopy(value)
                bad['q1']['c'] = replacement
                with self.assertRaises(ValueError):
                    flow.check(case, json.dumps(protocol.returned(bad)))

    def test_public_input_and_original_output_routes_stay_explicit_boundaries(self):
        rows = outputs.fixtures()
        for index in (17, 18, 19, 23, 30):
            self.assertEqual(rows[index]['seed_exit'], 2)
            self.assertEqual((rows[index]['expected']['error']['phase'],
                              rows[index]['expected']['error']['code']), (7, 10))

    def test_optional_output_never_cancels_identity_or_consumption_checks(self):
        rows = outputs.fixtures()
        self.assertEqual([rows[i]['expected']['error']['code'] for i in (20, 21, 22)], [4, 4, 3])
        for index in (13, 14, 15, 16, 20, 21, 22, 26, 27):
            case = rows[index]
            value = flow.expected_value(case)
            value['error'] = {'None': True}
            with self.assertRaises(ValueError):
                flow.check(case, json.dumps(protocol.returned(value)))


if __name__ == '__main__':
    unittest.main()

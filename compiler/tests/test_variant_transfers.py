"""Identity and diagnostic controls for the entry-product scale regression."""
import copy
import json
import unittest

from compiler import verify_variant_transfers as v


class VariantTransferTests(unittest.TestCase):
    def test_mid_product_multibranch_cases_keep_the_frozen_workload(self):
        cases = v.fixtures()[-3:]
        self.assertEqual([c['id'] for c in cases], ['C3434', 'C3435', 'C3436'])
        for case in cases:
            scale = case['entry_scale']
            self.assertEqual(scale['members'] ** scale['parameters'], scale['combinations'])
            self.assertEqual(scale['combinations'], 32)
            self.assertEqual(scale['late_case'], 31)
            self.assertEqual(case['source'].count('if b'), 8)
            body = case['source'].split('fn f(', 1)[1]
            self.assertEqual(body.count('.tag==1'), 5)
            self.assertEqual(case['fuel'], 100000000)
            self.assertEqual(v.flow.encode(case)[v.flow.HEADER:], case['source'].encode())

    def test_last_combination_must_preserve_each_original(self):
        accepted, fresh, swapped = v.fixtures()[-3:]
        self.assertEqual(accepted['expected']['queries'][0],
                         dict(found=True, a=5, b=5, c=5, d=5, flag=False))
        self.assertEqual(accepted['queries'][2]['aux'], 4)
        self.assertIn('v4:V{tag:1,payload:U{ticket:issue()}}', fresh['source'])
        self.assertIn('v0:p4,v1:p1,v2:p2,v3:p3,v4:p0', swapped['source'])
        for case in (fresh, swapped):
            error = case['expected']['error']
            self.assertEqual((error['phase'], error['code']), (9, 4))
            self.assertEqual(case['source'].encode()[error['byte_offset']:][:6], b'return')
            self.assertEqual(case['source'].index('return R{'), error['byte_offset'])
            self.assertGreater(v.flow.negative_controls(case, v.flow.expected_value(case)), 0)

    def test_wide_entry_counts_and_high_route_are_not_boolean_or_truncated(self):
        case = v.fixtures()[-3]
        value = v.flow.expected_value(case)
        v.flow.check(case, json.dumps(v.protocol.returned(value)))
        for key, replacement in [('a', True), ('c', 5.0), ('d', 4)]:
            bad = copy.deepcopy(value); bad['q0'][key] = replacement
            with self.assertRaises(ValueError):
                v.flow.check(case, json.dumps(v.protocol.returned(bad)))
        bad = copy.deepcopy(value); bad['q2']['a'] = 0
        with self.assertRaises(ValueError):
            v.flow.check(case, json.dumps(v.protocol.returned(bad)))

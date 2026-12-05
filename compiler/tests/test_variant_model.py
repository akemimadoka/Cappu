"""Union complete types preserve qualifiers and cannot become checked body owners."""
import copy
import json
import unittest

from compiler import verify_resource_model as model
from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_model as union
from compiler.tests.test_resource_model import observation


class VariantModelTests(unittest.TestCase):
    def test_independent_matrix_and_primitive_sentinel(self):
        cases = union.fixtures()
        self.assertEqual(len(cases), 30)
        self.assertEqual(sum('data' in c['expected'] for c in cases), 16)
        self.assertEqual(cases[0]['expected']['data']['types'][6]['kind'], 3)
        self.assertIsNone(cases[0]['checked_error'])

    def test_union_and_struct_pools_and_union_alias_identity(self):
        separate, aliases = union.fixtures()[17:19]
        a = separate['expected']['data']
        self.assertNotEqual(a['declarations'][0], a['declarations'][1])
        self.assertEqual([a['types'][i]['kind'] for i in a['declarations']], [3, 1])
        b = aliases['expected']['data']
        self.assertEqual(b['declarations'], [7, 7])
        for case in (separate, aliases):
            raw = observation(case)
            model.check(case, json.dumps(raw))
            raw['value']['data']['Some']['t7']['kind'] = 1
            with self.assertRaises(ValueError):
                model.check(case, json.dumps(raw))

    def test_full_capability_and_union_kind_cannot_be_forged(self):
        case = union.fixtures()[2]
        self.assertEqual(len(model.negative_controls(case, case['expected']['data'])), 9)
        raw = observation(case)
        for replacement in (True, 3.0):
            bad = copy.deepcopy(raw)
            bad['value']['data']['Some']['t9']['kind'] = replacement
            with self.assertRaises(ValueError):
                model.check(case, json.dumps(bad))
        wide = union.fixtures()[28]
        raw = observation(wide)
        model.check(wide, json.dumps(raw))
        raw['value']['data']['Some']['c69'] = 0
        with self.assertRaises(ValueError):
            model.check(wide, json.dumps(raw))

    def test_body_boundary_uses_declaration_and_exact_phase(self):
        for case in union.fixtures():
            if 'data' not in case['expected'] or 'union_name_offset' not in case:
                continue
            value = union.expected_guard(case)
            self.assertEqual(value['value']['body'], dict(phase=0, code=0, at=0))
            for name in ('contract', 'checked'):
                self.assertEqual(value['value'][name], dict(phase=5, code=10, at=case['union_name_offset']))
                bad = copy.deepcopy(value)
                bad['value'][name]['phase'] = False
                with self.assertRaises(ValueError):
                    protocol.require_equal(case, bad, value, 'bad_phase')


if __name__ == '__main__':
    unittest.main()

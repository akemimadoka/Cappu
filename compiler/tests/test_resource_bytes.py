"""Frozen byte oracles and strict observations across resource ownership stages."""
import copy
import json
import unittest

from compiler import verify_resource_bytes as v


class ResourceByteTests(unittest.TestCase):
    def test_sources_grants_and_fuel_remain_independent_of_the_observer(self):
        cases = v.fixtures()
        self.assertEqual((len(cases), sum('error' in c['expected'] for c in cases)), (34, 14))
        for case in cases:
            self.assertEqual(v.encode(case)[v.flow.HEADER:], case['source'].encode())
            self.assertEqual(v.check(case, json.dumps(v.protocol.returned(v.expected_output(case))))['status'], 'returned')
        self.assertEqual(cases[1]['expected']['data']['literals'][0]['value'], 255)
        self.assertEqual(cases[14]['expected']['error']['code'], 1)
        self.assertIn('// 夏', cases[-1]['source'])

    def test_every_observed_scalar_and_unused_row_is_checked(self):
        for case in v.fixtures():
            self.assertGreater(v.negative_controls(case), 0)

    def test_protocol_rejects_numeric_coercions_extra_fields_and_hidden_effects(self):
        case = v.fixtures()[0]
        base = v.protocol.returned(v.expected_output(case))
        for field, bad in [('type_id', True), ('value', 65.0), ('kind', True)]:
            raw = copy.deepcopy(base); raw['value']['data']['Some']['l0'][field] = bad
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(raw))
        for mutate in [lambda r: r['issued'].append(0),
                       lambda r: r['value']['data']['Some']['l7'].__setitem__('value', 65),
                       lambda r: r['value'].__setitem__('extra', 0),
                       lambda r: r.__setitem__('choices_used', False)]:
            raw = copy.deepcopy(base); mutate(raw)
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(raw))
        raw = json.dumps(base).replace('"status": "returned"', '"status":"returned","status":"returned"')
        with self.assertRaises(ValueError):
            v.check(case, raw)

    def test_only_literal_order_is_normalized_without_erasing_spans(self):
        case = v.fixtures()[31]
        raw = v.protocol.returned(v.expected_output(case)); data = raw['value']['data']['Some']
        data['l0'], data['l1'] = data['l1'], data['l0']
        v.check(case, json.dumps(raw))
        data['l0']['start'] += 1
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(raw))

    def test_malformed_shapes_are_failed_observations(self):
        case = v.fixtures()[0]
        for raw in [[], {'value': None}, v.protocol.returned({'data': [], 'error': {'None': True}})]:
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(raw))

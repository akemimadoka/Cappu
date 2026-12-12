import copy
import json
import unittest

from compiler import verify_conditional_fresh_output as v


class ConditionalFreshOutputProtocolTests(unittest.TestCase):
    def test_fixed_sources_and_exact_observations(self):
        for case in v.fixtures():
            value = case['expected']
            self.assertEqual(v.check(case, json.dumps(v.protocol.returned(value))), value)
            self.assertEqual(len(v.controls(case, value)), len(v.KEYS))
            for factory in ('source', 'explicit'):
                packed = v.encode(case, factory)
                self.assertEqual(packed[0], int(factory == 'source'))
                self.assertEqual(packed[5], len(case['grants']))
                offset = 6
                for function, operation in case['grants']:
                    self.assertEqual(int.from_bytes(packed[offset:offset + 4], 'little'), function)
                    self.assertEqual(packed[offset + 4], operation)
                    offset += 5
                self.assertEqual(packed[offset:], case['source'].encode())
                at = int.from_bytes(packed[1:5], 'little')
                self.assertTrue(case['source'][at:].startswith(case['focus'] + '('))

    def test_absent_input_still_requires_fresh_source_authorization(self):
        accepted, rejected = v.fixtures()[0], v.fixtures()[-1]
        self.assertEqual(accepted['source'], rejected['source'])
        self.assertEqual(rejected['id'], 'C4519')
        self.assertEqual(rejected['grants'], accepted['grants'][1:])
        self.assertEqual(rejected['expected']['phase'], 9)
        self.assertEqual(rejected['expected']['code'], 5)
        self.assertTrue(rejected['source'][rejected['expected']['at']:].startswith('issue('))

    def test_rejects_untyped_or_incomplete_evidence(self):
        case = v.fixtures()[0]
        for key, value in [('may_fresh', True), ('rigid', 1.0), ('phase', False)]:
            bad = v.protocol.returned(copy.deepcopy(case['expected']))
            bad['value'][key] = value
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))
        for field in ('issued', 'consumed', 'capabilities_consumed'):
            bad = v.protocol.returned(copy.deepcopy(case['expected']))
            bad[field].append(0)
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(bad))
        bad = v.protocol.returned(copy.deepcopy(case['expected']))
        del bad['value']['fresh']
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(bad))
        raw = json.dumps(v.protocol.returned(case['expected'])).replace('"routes": 1', '"routes": 1, "routes": 1')
        with self.assertRaises(ValueError):
            v.check(case, raw)


if __name__ == '__main__':
    unittest.main()

"""Ordinary resource typing evidence must retain exact metadata and owner boundaries."""
import copy
import json
import unittest
from compiler import verify_resource_typing as v


def observation(case):
    data = case['expected']['data']; raw = dict(types=data['types'], bits=data['bits'])
    for name, prefix, _, _, _, cap, zero in v.TABLES:
        raw[name] = len(data[name])
        for i in range(cap):
            raw[prefix + str(i)] = copy.deepcopy(data[name][i] if i < len(data[name]) else zero)
    return v.protocol.returned(dict(data={'Some': raw}, error={'None': True}))


class ResourceTypingTests(unittest.TestCase):
    def test_complete_alias_constructor_metadata_is_checked(self):
        case = v.fixtures()[4]; raw = observation(case)
        self.assertEqual(v.check(case, json.dumps(raw)), case['expected']['data'])
        raw['value']['data']['Some']['i0']['field'] = 1
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(raw))

    def test_real_projection_and_every_node_metadata_are_checked(self):
        case = v.fixtures()[5]
        self.assertEqual(len(v.negative_controls(case, case['expected']['data'])), 10)
        raw = observation(case)
        raw['value']['data']['Some']['n6']['index'] = 0
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(raw))

    def test_success_none_tag_requires_boolean(self):
        case = v.fixtures()[0]; raw = observation(case)
        raw['value']['error']['None'] = 1
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(raw))

    def test_unused_rows_cannot_hide_data(self):
        case = v.fixtures()[0]; raw = observation(case)
        raw['value']['data']['Some']['o63'] = 7
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(raw))

    def test_count_and_target_metadata_are_strict(self):
        case = v.fixtures()[0]
        for key, bad in [('nodes', 65), ('nodes', True), ('bits', 32), ('types', True)]:
            with self.subTest(key=key, bad=bad):
                raw = observation(case); raw['value']['data']['Some'][key] = bad
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(raw))

    def test_type_success_does_not_claim_original_identity(self):
        case = v.fixtures()[11]
        self.assertIn('return issue();', case['source'])
        self.assertIsNotNone(v.check(case, json.dumps(observation(case))))


if __name__ == '__main__':
    unittest.main()

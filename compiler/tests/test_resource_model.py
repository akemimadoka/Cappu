"""Complete resource type observations must not lose qualifier or owner metadata."""
import copy
import json
import unittest
from compiler import verify_resource_model as v


def observation(case):
    data = case['expected']['data']; raw = {}
    for name, prefix, _, _, _, cap, zero in v.TABLES:
        raw[name] = len(data[name])
        for i in range(cap):
            raw[prefix + str(i)] = copy.deepcopy(data[name][i] if i < len(data[name]) else zero)
    return v.protocol.returned(dict(data={'Some': raw}, error={'None': True}))


class ResourceModelTests(unittest.TestCase):
    def test_corrupt_complete_types_and_qualifications_are_rejected(self):
        case = v.fixtures()[6]
        raw = observation(case)
        self.assertIsNotNone(v.check(case, json.dumps(raw)))
        self.assertEqual(len(v.negative_controls(case, case['expected']['data'])), 9)

    def test_success_none_tag_requires_boolean(self):
        case = v.fixtures()[0]; raw = observation(case)
        raw['value']['error']['None'] = 1
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(raw))

    def test_unused_observer_rows_cannot_hide_data(self):
        case = v.fixtures()[0]; raw = observation(case)
        raw['value']['data']['Some']['c159'] = 7
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(raw))

    def test_observer_count_cannot_truncate_model(self):
        case = v.fixtures()[0]; raw = observation(case)
        raw['value']['data']['Some']['types'] = 41
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(raw))

    def test_wide_graph_preserves_the_seventieth_capability(self):
        case = v.fixtures()[16]; raw = observation(case)
        self.assertIsNotNone(v.check(case, json.dumps(raw)))
        raw['value']['data']['Some']['c69'] = 0
        with self.assertRaises(ValueError):
            v.check(case, json.dumps(raw))


if __name__ == '__main__':
    unittest.main()

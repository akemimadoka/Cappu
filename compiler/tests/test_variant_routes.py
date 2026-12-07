"""Original routes retain full identity, source positions and strict observations."""
import copy
import json
import unittest

from compiler import verify_variant_routes as routes


class VariantRouteTests(unittest.TestCase):
    def test_multiple_destinations_use_complete_table_not_legacy_none(self):
        cases, _ = routes.fixtures()
        for i in (0, 1, 2, 3, 14, 15, 17, 18, 23, 27):
            rows = cases[i]['expected']['queries']
            self.assertEqual((rows[0]['a'], rows[0]['b'], rows[0]['c'], rows[0]['d'], rows[0]['flag']), (2, 1, 2, 1, False))
            self.assertEqual([row['b'] for row in rows[1:]], [0, 1])
            self.assertEqual([row['d'] for row in rows[1:]], [0, 1])
        self.assertEqual(cases[0]['seed_exit'], 0)
        self.assertEqual(cases[17]['seed_diagnostics'], ['E3013'])

    def test_new_sources_and_equal_counts_cannot_replace_rigid_inputs(self):
        cases, _ = routes.fixtures()
        for i, code in ((6, 3), (7, 4), (8, 4), (25, 4), (26, 4), (29, 4), (31, 6), (33, 2), (34, 2), (39, 4)):
            self.assertEqual(cases[i]['expected']['error']['code'], code)
        for i in (7, 8, 29, 39):
            bad = routes.flow.expected_value(cases[i]);bad['error'] = copy.deepcopy(routes.flow.NONE)
            with self.assertRaises(ValueError):
                routes.flow.check(cases[i], json.dumps(routes.protocol.returned(bad)))

    def test_conflicts_and_unsupported_path_shapes_remain_distinct(self):
        cases, _ = routes.fixtures()
        for i in (9, 19, 20, 30):
            self.assertEqual((cases[i]['expected']['error']['phase'], cases[i]['expected']['error']['code']), (7, 5))
            at = cases[i]['expected']['error']['byte_offset']
            self.assertEqual(cases[i]['source'].encode()[at:at+7], b'return.')
        for i in (10, 21, 42):
            self.assertEqual(cases[i]['expected']['error']['code'], 10)
        self.assertEqual(cases[22]['expected'], {'queries': []})
        self.assertEqual(cases[37]['expected']['error']['code'], 8)

    def test_high_route_is_not_truncated_or_conflated_with_boolean(self):
        _, probes = routes.fixtures();c = probes[0]
        self.assertEqual(c['expected']['queries'][0]['a'], 70)
        self.assertEqual(c['queries'][1]['aux'], 69)
        self.assertEqual(c['expected']['queries'][1]['d'], 69)
        value = routes.flow.expected_value(c)
        for path, replacement in ((('q0', 'a'), True), (('q1', 'flag'), 1), (('q1', 'b'), 69.0)):
            bad = copy.deepcopy(value);bad[path[0]][path[1]] = replacement
            with self.assertRaises(ValueError):
                routes.flow.check(c, json.dumps(routes.protocol.returned(bad)))

    def test_utf8_crlf_source_remains_frozen(self):
        cases, _ = routes.fixtures();c = cases[27]
        self.assertIn('夏\r\n', c['source'])
        self.assertNotIn('error', c['expected'])
        self.assertEqual(cases[28]['seed_exit'], 0)
        self.assertEqual(cases[32]['seed_exit'], 0)


if __name__ == '__main__':
    unittest.main()

"""The capability observation oracle retains absence, identity and type boundaries."""
import json
import unittest

from compiler import verify_tagged_capabilities as tags


class TaggedCapabilitiesTests(unittest.TestCase):
    def test_current_and_unknown_edges_have_independent_expected_members(self):
        cases, _ = tags.fixtures()
        current, empty, unknown = [tags.expected(cases[i])['observation'] for i in (0, 1, 5)]
        self.assertEqual((current['yes'], current['no'], current['yes_count']), (True, False, 1))
        self.assertEqual((empty['yes'], empty['no'], empty['no_first']), (False, True, True))
        self.assertEqual((unknown['yes'], unknown['no'], unknown['yes_last'], unknown['no_first']), (True, True, True, True))
        self.assertEqual(cases[0]['seed_diagnostics'], ['E3002'])
        self.assertEqual(cases[5]['seed_exit'], 0)

    def test_leaks_double_moves_authorization_and_overwrite_remain_rejected(self):
        cases, _ = tags.fixtures()
        self.assertEqual([cases[i]['expected']['code'] for i in (9, 10, 11, 12, 22, 23, 24)], [2, 1, 1, 1, 2, 2, 5])
        self.assertIs(cases[24]['host'], False)
        self.assertEqual(cases[23]['source'].encode()[cases[23]['expected']['at']:][:10], b'v=V{tag:0,')

    def test_wide_members_are_counts_and_bits_with_strict_types(self):
        _, probes = tags.fixtures()
        c = probes[0]
        out = tags.expected(c)
        self.assertEqual((out['observation']['count'], out['observation']['yes_count'], out['observation']['no_count']), (70, 1, 69))
        self.assertIs(out['observation']['yes_last'], True)
        for field, replacement in (('yes_last', 1), ('yes_count', True), ('count', 70.0)):
            bad = tags.expected(c);bad['observation'][field] = replacement
            with self.assertRaises(ValueError):
                tags.check(c, json.dumps(tags.protocol.returned(bad)))

    def test_utf8_anchor_is_source_byte_not_character_index(self):
        cases, _ = tags.fixtures()
        c = cases[29]
        self.assertIn('夏\r\n', c['source'])
        self.assertEqual(c['expected'], dict(phase=0, code=0, at=0))
        at = c['proof_queries'][0]['at']
        self.assertEqual(c['source'].encode()[at:at+2], b'==')
        self.assertEqual(at, c['source'].index('v.tag==1')+7)

    def test_partial_owner_loop_join_and_sibling_obligations(self):
        cases, _ = tags.fixtures()
        partial, loop = [tags.expected(cases[i])['observation'] for i in (30, 31)]
        self.assertEqual((partial['guarded'], partial['yes'], partial['no']), (False, True, True))
        self.assertEqual((loop['guarded'], loop['yes_count'], loop['no_count']), (True, 1, 1))
        self.assertEqual([cases[i]['expected']['code'] for i in (32, 33)], [0, 2])


if __name__ == '__main__':
    unittest.main()

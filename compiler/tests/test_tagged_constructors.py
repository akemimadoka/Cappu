"""Finite construction, canonical identities and obligations are distinct observations."""
import json
import unittest

from compiler import verify_tagged_constructors as tags


class TaggedConstructorsTests(unittest.TestCase):
    def test_alias_members_use_the_canonical_union_fields(self):
        c = tags.fixtures()[0][26]; d = c['expected']['metadata']
        self.assertEqual(d['tagged'][0]['payload_owner'], 0)
        self.assertEqual(d['tagged'][0]['owner'], 2)
        self.assertEqual((d['tagged'][0]['tag'], d['tagged'][0]['payload']), (4, 5))
        self.assertEqual([x['member'] for x in d['cases']], [0, 1])
        bad = tags.expected(c); bad['metadata']['Some']['c0']['member'] = 2
        with self.assertRaises(ValueError): tags.check(c, json.dumps(tags.protocol.returned(bad)))

    def test_nominal_classes_and_field_order_are_preserved(self):
        cases, _ = tags.fixtures(); d = cases[27]['expected']['metadata']
        self.assertEqual([x['owner'] for x in d['tagged']], [1, 2])
        self.assertEqual([x['member'] for x in d['cases']], [0, 1, 1, 0])
        self.assertEqual(cases[28]['expected']['checked']['code'], 12)
        d = cases[29]['expected']['metadata']['tagged'][0]
        self.assertEqual((d['tag'], d['payload']), (3, 2))

    def test_moves_do_not_discharge_linear_resources(self):
        cases, _ = tags.fixtures()
        for i in (35, 36):
            self.assertEqual(cases[i]['expected']['moves'], tags.ZERO)
            self.assertEqual((cases[i]['expected']['checked']['phase'], cases[i]['expected']['checked']['code']), (9, 2))
        self.assertEqual(cases[34]['expected']['moves']['code'], 12)
        self.assertEqual(cases[37]['scope'], 'single-file-grant-boundary')

    def test_closed_writes_and_pending_refinement_have_explicit_boundaries(self):
        cases, _ = tags.fixtures()
        for i in (18, 19, 20, 21, 25):
            self.assertIsNone(cases[i]['expected']['metadata'])
            self.assertEqual((cases[i]['expected']['moves']['phase'], cases[i]['expected']['moves']['code']), (6, 10))
        for i in (17, 22, 23, 24): self.assertEqual(cases[i]['expected']['checked'], tags.ZERO)
        self.assertEqual(cases[38]['seed_exit'], 0)
        self.assertEqual(cases[38]['scope'], 'tag-refinement-pending')
        self.assertEqual(cases[38]['expected']['moves']['code'], 11)

    def test_numeric_domains_wide_last_case_and_padding_are_strict(self):
        cases, probes = tags.fixtures()
        self.assertEqual(cases[8]['expected']['metadata']['cases'][0]['value'], 2147483648)
        self.assertIs(cases[8]['expected']['metadata']['cases'][0]['negative'], True)
        self.assertEqual(cases[9]['expected']['metadata']['cases'][1]['value'], 18446744073709551615)
        d = tags.expected(probes[0])['metadata']['Some']
        self.assertEqual((d['cases'], d['last']['value'], d['last']['member']), (70, 69, 69))
        for key, value in (('owner', 0.0), ('owner', False)):
            bad = tags.expected(cases[0]); bad['metadata']['Some']['t1'][key] = value
            with self.assertRaises(ValueError): tags.check(cases[0], json.dumps(tags.protocol.returned(bad)))


if __name__ == '__main__':
    unittest.main()

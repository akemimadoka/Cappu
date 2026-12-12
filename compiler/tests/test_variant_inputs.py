"""Conditional input facts retain independent origins and exact source ownership."""
import json
import unittest

from compiler import verify_variant_inputs as inputs


class VariantInputTests(unittest.TestCase):
    def test_origins_stay_distinct_and_siblings_are_not_exclusive(self):
        cases, _ = inputs.fixtures()
        self.assertEqual(cases[0]['expected']['queries'][0], inputs.flow.EMPTY | dict(found=True,a=2,b=2,c=2,d=1,flag=True))
        pair = cases[28]['expected']['queries']
        self.assertEqual((pair[0]['a'],pair[0]['c']), (4,4))
        self.assertFalse(pair[-2]['flag']);self.assertTrue(pair[-1]['flag'])
        self.assertEqual(cases[40]['expected']['error']['code'], 5)
        self.assertEqual(cases[44]['expected']['queries'][0]['c'], 3)

    def test_empty_inputs_consumption_and_partial_capabilities_are_separate(self):
        cases, _ = inputs.fixtures()
        for i in (13, 14):
            self.assertEqual([q['d'] for q in cases[i]['expected']['queries'][1:3]], [1,1])
        for i in (17, 18, 43):
            metadata = cases[i]['expected']['queries']
            self.assertEqual((metadata[0]['a'],metadata[0]['b'],metadata[0]['d']), (1,1,0))
            self.assertEqual(metadata[1]['d'], 2)
        self.assertEqual(cases[19]['expected']['error']['code'], 2)
        self.assertEqual(cases[35]['expected']['error']['code'], 3)
        self.assertEqual(cases[36]['expected']['error']['code'], 4)

    def test_failed_path_witness_points_to_actual_error_and_checks_grants(self):
        cases, _ = inputs.fixtures();c = cases[32]
        self.assertEqual((c['expected']['error']['phase'],c['expected']['error']['code']), (8,1))
        at = c['expected']['error']['byte_offset']
        self.assertEqual(c['source'].encode()[at:at+2], b'v)')
        self.assertGreater(at, c['source'].index('fn forward'))
        for i in (33, 34):
            self.assertEqual((cases[i]['expected']['error']['phase'],cases[i]['expected']['error']['code']), (8,11))
        self.assertEqual((cases[45]['expected']['error']['phase'],cases[45]['expected']['error']['code']), (9,5))
        self.assertEqual(cases[45]['grants'], [])

    def test_source_positions_are_bytes_and_observations_keep_scalar_types(self):
        cases, _ = inputs.fixtures();c = cases[38]
        self.assertIn('夏\r\n', c['source'])
        at = c['expected']['queries'][3]['c']
        self.assertEqual(c['source'].encode()[at:at+6], b'return')
        self.assertEqual(at, c['source'].index('return <- v.payload.left;')+2)
        for field,value in (('a',True),('c',2.0),('flag',1)):
            bad=inputs.flow.expected_value(c);bad['q0'][field]=value
            with self.assertRaises(ValueError):
                inputs.flow.check(c,json.dumps(inputs.protocol.returned(bad)))

    def test_high_member_has_its_own_seventieth_input_origin(self):
        _, probes = inputs.fixtures();c = probes[0];q=c['expected']['queries']
        self.assertEqual((q[0]['a'],q[0]['b'],q[0]['c']), (70,70,70))
        self.assertEqual(q[1]['c'], 69)
        self.assertEqual(q[2]['a'], 69)
        self.assertIs(q[3]['flag'], True)
        self.assertEqual(c['fuel'], 100000000)
        bad=inputs.flow.expected_value(c);bad['q0']['c']=1
        with self.assertRaises(ValueError):
            inputs.flow.check(c,json.dumps(inputs.protocol.returned(bad)))

    def test_scope_boundaries_remain_explicit(self):
        cases, _ = inputs.fixtures()
        for i in (21,25,39):
            self.assertEqual((cases[i]['expected']['error']['phase'],cases[i]['expected']['error']['code']), (7,10))
        self.assertEqual(cases[26]['expected'], {'queries': []})
        self.assertEqual(cases[27]['expected'], {'queries': []})
        self.assertEqual(cases[27]['seed_exit'], 0)
        self.assertEqual(cases[41]['expected']['error']['code'], 8)
        self.assertEqual(cases[42]['expected']['queries'][0]['b'], 0)
        self.assertFalse(cases[42]['expected']['queries'][1]['flag'])


if __name__ == '__main__':
    unittest.main()

"""Independent protocol, authority, and origin-oracle controls for checked flow."""
import copy
import json
import struct
import unittest
from compiler import verify_resource_flow as v

class ResourceFlowTests(unittest.TestCase):
    def test_all_fixed_verdicts_and_consumer_queries_are_exact(self):
        cases=v.fixtures()
        self.assertEqual(len(cases),40)
        self.assertEqual(sum('error' in c['expected'] for c in cases),20)
        self.assertEqual(sum(len(c['queries']) for c in cases),22)
        for case in cases:
            raw=v.protocol.returned(v.expected_value(case))
            self.assertEqual(v.check(case,json.dumps(raw)),v.expected_value(case))

    def test_wire_carries_grants_and_queries_without_altering_source(self):
        for case in v.fixtures():
            raw=v.encode(case)
            self.assertEqual(raw[v.HEADER:],case['source'].encode())
            self.assertEqual(raw[0],len(case['grants']))
            self.assertEqual(raw[321],len(case['queries']))
            for i,g in enumerate(case['grants']):
                self.assertEqual(struct.unpack_from('<IB',raw,1+i*5),(g['function'],g['operation']))
            for i,q in enumerate(case['queries']):
                self.assertEqual(struct.unpack_from('<BII',raw,322+i*9),(q['kind'],q['index'],q['aux']))

    def test_missing_duplicate_extra_and_wrong_binding_are_rejected(self):
        cases=v.fixtures()
        for i in range(28,33):
            case=cases[i]
            self.assertEqual(case['expected']['error']['phase'],9)
            self.assertEqual(case['expected']['error']['code'],5)
        self.assertEqual(len(cases[28]['grants']),5)
        self.assertEqual(cases[29]['grants'][0],cases[29]['grants'][-1])
        self.assertEqual(cases[30]['grants'][-1]['function'],99)
        self.assertEqual(cases[32]['grants'][0]['operation'],2)

    def test_origin_violation_is_distinct_from_unauthorized_consumption(self):
        cases=v.fixtures()
        self.assertEqual(cases[5]['expected']['error']['code'],3)
        self.assertEqual(cases[6]['expected']['error']['code'],4)
        self.assertEqual(cases[12]['expected']['error']['code'],4)
        self.assertIn('a:p.b,b:p.a',cases[12]['source'])

    def test_each_observed_scalar_is_guarded_including_unused_slots(self):
        for case in v.fixtures():
            self.assertGreaterEqual(v.negative_controls(case,v.expected_value(case)),48)

    def test_bool_int_float_and_false_none_are_not_interchangeable(self):
        case=v.fixtures()[0]
        for key,bad in [('a',True),('a',2.0),('flag',1),('found',1)]:
            raw=v.protocol.returned(v.expected_value(case));raw['value']['q0'][key]=bad
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))
        raw=v.protocol.returned(v.expected_value(case));raw['value']['error']['None']=1
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_duplicate_fields_hidden_effects_and_extra_metadata_fail(self):
        case=v.fixtures()[0]
        for mutate in [lambda x:x['issued'].append(0),lambda x:x['consumed'].append(0),
                       lambda x:x['capabilities_consumed'].append(0),lambda x:x.__setitem__('choices_used',False),
                       lambda x:x['value'].__setitem__('extra',0)]:
            raw=v.protocol.returned(v.expected_value(case));mutate(raw)
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))
        raw=json.dumps(v.protocol.returned(v.expected_value(case))).replace('"found": true','"found": true, "found": true',1)
        with self.assertRaises(ValueError):v.check(case,raw)

    def test_diagnostics_preserve_phase_code_and_original_source_position(self):
        case=v.fixtures()[6]
        expected=v.expected_value(case)
        for key,value in [('phase',8),('code',3)]:
            raw=v.protocol.returned(copy.deepcopy(expected));raw['value']['error']['Some'][key]=value
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))
        raw=v.protocol.returned(copy.deepcopy(expected));raw['value']['error']['Some']['position']['byte_offset']+=1
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_rigid_input_and_generative_site_have_distinct_queries(self):
        cases=v.fixtures()
        self.assertEqual(cases[1]['expected']['queries'][0]['a'],1)
        self.assertEqual(cases[0]['expected']['queries'][0]['a'],2)
        self.assertIn('while i<2',cases[20]['source'])
        self.assertEqual(cases[22]['expected']['queries'][0]['found'],False)

    def test_high_concept_id_and_post_move_guard_remain_separate(self):
        cases=v.fixtures()
        self.assertEqual(cases[33]['expected']['error']['phase'],8)
        self.assertIn('linear concept C69{}',cases[34]['source'])
        self.assertIn('~C00',cases[34]['source'])
        self.assertEqual(cases[35]['expected']['error']['code'],3)

    def test_rigid_origins_are_not_widened_by_branch_or_loop_joins(self):
        cases=v.fixtures()
        for i in [9,10,19,24]:self.assertEqual(cases[i]['expected']['error']['code'],6)
        self.assertIn('a:p.b,b:p.a',cases[10]['source'])

    def test_overlap_distinguishes_parser_boundary_from_flow_acceptance(self):
        rows=v.overlap_cases()
        self.assertEqual(len(rows),17)
        boundary=next(c for c in rows if c['id']=='C721')
        normalized=rows[-1]
        self.assertEqual(boundary['coverage'],'upstream-parser-boundary')
        self.assertEqual(boundary['expected']['error']['phase'],0)
        self.assertEqual(normalized['expected'],{'queries':[]})
        self.assertEqual(boundary['source'].replace('let mut i=0usize;','let mut i:usize=0;'),normalized['source'])
        rejected=next(c for c in rows if c['id']=='C714')
        raw=v.protocol.returned(v.expected_value(rejected));raw['value']['error']['Some']['code']=10
        with self.assertRaises(ValueError):v.check(rejected,json.dumps(raw))

    def test_loop_generalization_probes_keep_input_origin_rigid(self):
        data=v.protocol.decode(v.FIXTURES.read_text(encoding='utf8'))
        self.assertEqual(len(data['probes']),6)
        for c in data['probes']:
            self.assertEqual(v.check(c,json.dumps(v.protocol.returned(v.expected_value(c)))),v.expected_value(c))
        self.assertEqual(data['probes'][0]['expected']['error']['code'],10)
        self.assertIn('x=id(x)',data['probes'][2]['source'])
        self.assertEqual(data['probes'][-1]['expected']['error']['code'],2)

if __name__=='__main__':unittest.main()

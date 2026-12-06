"""Strict observation and independent oracle controls for ownership contracts."""
import copy
import json
import unittest
from compiler import verify_resource_contracts as v

def observation(case):
    data=case['expected']['data'];raw={k:data[k] for k in v.META}
    for name,prefix,_,_,_,cap,zero in v.TABLES:
        raw[name]=len(data[name])
        for i in range(cap):raw[prefix+str(i)]=copy.deepcopy(data[name][i] if i<len(data[name]) else zero)
    return v.protocol.returned(dict(data={'Some':raw},error={'None':True}))

class ResourceContractTests(unittest.TestCase):
    def test_all_twenty_complete_tables_have_an_exact_observation(self):
        accepted=[c for c in v.fixtures() if 'data' in c['expected']]
        self.assertEqual(len(accepted),20)
        for case in accepted:
            with self.subTest(case=case['id']):self.assertEqual(v.check(case,json.dumps(observation(case))),case['expected']['data'])

    def test_routing_metadata_is_not_reduced_to_capability_counts(self):
        case=v.fixtures()[7]
        for row,key,bad in [('l0','destination',{'Some':3}),('l1','parameter',0),('l2','type_id',7),('f0','explicit',False),('l0','at',0)]:
            raw=observation(case);raw['value']['data']['Some'][row][key]=bad
            with self.subTest(row=row,key=key),self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_real_field_paths_preserve_promoted_alias_identity(self):
        case=v.fixtures()[9]
        self.assertEqual(case['expected']['data']['paths'],[1,0,1,0])
        for key,bad in [('p0',0),('p1',1),('paths',True),('paths',129)]:
            raw=observation(case);raw['value']['data']['Some'][key]=bad
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_consumption_keeps_concept_and_original_operator_identity(self):
        case=v.fixtures()[13];data=case['expected']['data']
        self.assertEqual([c['concept_id'] for c in data['consumed']],list(range(70)))
        for key,bad in [('concept_id',0),('at',0),('concept_id',True)]:
            raw=observation(case);raw['value']['data']['Some']['c69'][key]=bad
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_unused_rows_and_integer_none_tags_are_rejected(self):
        case=v.fixtures()[1]
        raw=observation(case);raw['value']['error']['None']=1
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))
        raw=observation(case);raw['value']['data']['Some']['l31']['at']=1
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))
        raw=observation(case);raw['value']['data']['Some']['l0']['destination']['Some']=True
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_all_scalar_metadata_mutations_fail_including_ranges(self):
        case=v.fixtures()[8]
        self.assertGreater(v.negative_controls(case,case['expected']['data']),50)

    def test_hidden_effects_duplicate_keys_and_extra_fields_are_rejected(self):
        case=v.fixtures()[0]
        for mutate in [lambda r:r['issued'].append(1),lambda r:r['value'].__setitem__('extra',0),lambda r:r['value']['data']['Some'].__setitem__('functions',False)]:
            raw=observation(case);mutate(raw)
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))
        text=json.dumps(observation(case)).replace('"types": 7','"types": 7, "types": 7')
        with self.assertRaises(ValueError):v.check(case,text)

    def test_normal_diagnostic_positions_and_protocol_are_exact(self):
        case=v.fixtures()[-1];e=case['expected']['error']
        raw=v.protocol.returned(dict(data=v.NONE,error={'Some':dict(phase=e['phase'],code=e['code'],position=v.position(case['source'].encode(),e['byte_offset']))}))
        self.assertIsNone(v.check(case,json.dumps(raw)))
        raw['value']['error']['Some']['code']=True
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_body_identity_failure_is_not_mislabeled_as_a_signature_error(self):
        probe=v.protocol.decode(v.FIXTURES.read_text(encoding='utf8'))['probes'][-1]
        self.assertEqual(probe['id'],'wrong-body-identity')
        self.assertIn('{return issue();}',probe['source'])
        raw=v.protocol.returned(dict(data={'Some':copy.deepcopy(probe['expected']['data'])},error={'None':True}))
        self.assertIsNotNone(v.check(probe,json.dumps(raw),compact=True))
        raw['value']['data']['Some']['leaves']=False
        with self.assertRaises(ValueError):v.check(probe,json.dumps(raw),compact=True)

if __name__=='__main__':unittest.main()

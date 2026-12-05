"""Adversarial controls for the storage observation protocol and exact oracle."""
import copy
import json
import unittest
from compiler import verify_resource_storage as v


def observation(case):
    data=case['expected']['data'];raw={k:data[k] for k in v.META}
    for name,prefix,_,_,_,cap,zero in v.TABLES:
        raw[name]=len(data[name])
        for i in range(cap):
            row=copy.deepcopy(data[name][i] if i<len(data[name]) else zero)
            if name=='scopes' and i<len(data[name]):
                statements=row['statements'];row['statements']=len(statements)
                row.update({f's{j}':statements[j] if j<len(statements) else 0 for j in range(8)})
            raw[prefix+str(i)]=row
    return v.protocol.returned(dict(data={'Some':raw},error={'None':True}))


class ResourceStorageTests(unittest.TestCase):
    def test_all_frozen_acceptances_have_an_exact_protocol(self):
        for case in v.fixtures():
            if 'data' in case['expected']:
                with self.subTest(case=case['id']):
                    self.assertEqual(v.check(case,json.dumps(observation(case))),case['expected']['data'])

    def test_real_path_parent_root_and_owner_metadata_are_not_erased(self):
        case=v.fixtures()[1]
        for row,key,bad in [('p4','depth',1),('p4','s0',0),('p4','past_end',{'Some':0}),('v4','scope',99)]:
            with self.subTest(row=row,key=key):
                raw=observation(case);raw['value']['data']['Some'][row][key]=bad
                with self.assertRaises(ValueError):v.check(case,json.dumps(raw))
        for key in ('root','parent','type_id'):
            raw=observation(case);raw['value']['data']['Some']['p4']['item'][key]={'None':True} if key=='parent' else 99
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_scope_parent_member_range_and_statement_order_are_checked(self):
        case=v.fixtures()[2]
        for key,bad in [('s0',0),('statements',1),('unexpected',0)]:
            raw=observation(case);raw['value']['data']['Some']['s0'][key]=bad
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))
        raw=observation(case);raw['value']['data']['Some']['s0']['item']['members']['start']=0
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_boundaries_cannot_change_overwrite_target_or_operation(self):
        case=v.fixtures()[5]
        for key,bad in [('place',{'Some':4}),('kind',5),('value',{'Some':9}),('at',0)]:
            raw=observation(case);raw['value']['data']['Some']['b2'][key]=bad
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_strict_boolean_tags_and_counts(self):
        case=v.fixtures()[0]
        for row,key,bad in [(None,'places',33),(None,'places',True),(None,'types',True),('p0','same_self',1),('s0','statements',True)]:
            raw=observation(case);target=raw['value']['data']['Some']
            if row is not None:target=target[row]
            target[key]=bad
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))
        raw=observation(case);raw['value']['error']['None']=1
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_unused_rows_and_nested_statement_slots_must_be_zero(self):
        case=v.fixtures()[0]
        for row,key in [('p31','depth'),('s0','s7')]:
            raw=observation(case);raw['value']['data']['Some'][row][key]=9
            with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_same_place_queries_and_all_scalar_leaves_are_checked(self):
        case=v.fixtures()[5]
        self.assertGreater(v.negative_controls(case,case['expected']['data']),200)
        raw=observation(case);raw['value']['data']['Some']['p5']['same_previous']=True
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_preparation_success_does_not_assert_resource_identity_proof(self):
        case=v.fixtures()[11]
        self.assertIn('return issue();',case['source'])
        self.assertIsNotNone(v.check(case,json.dumps(observation(case))))


if __name__=='__main__':
    unittest.main()

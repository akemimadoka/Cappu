"""Fail-closed controls for the move-stage semantic boundary observer."""
import copy
import json
import struct
import unittest
from compiler import verify_resource_moves as v

class ResourceMoveTests(unittest.TestCase):
    def test_fixed_source_oracles_and_positions(self):
        rows=v.fixtures()
        self.assertEqual(len(rows),31)
        self.assertEqual(sum('error' in c['expected'] for c in rows),10)
        for c in rows:
            self.assertEqual(v.check(c,json.dumps(v.protocol.returned(v.expected_value(c)))),v.expected_value(c))
            if 'error' in c['expected']:
                self.assertEqual(c['expected']['error']['code'],1)
                self.assertGreater(c['expected']['error']['byte_offset'],0)

    def test_query_transport_preserves_exact_source_and_real_paths(self):
        for c in v.fixtures():
            raw=v.encode(c)
            self.assertEqual(raw[v.HEADER_BYTES:],c['source'].encode())
            self.assertEqual(raw[0],len(c['queries']))
            for i,q in enumerate(c['queries']):
                fields=struct.unpack_from('<BIBIB8I',raw,1+i*v.RECORD_BYTES)
                self.assertEqual(fields[:5],(q['kind'],q['at'],q['root_kind'],q['root'],len(q['path'])))
                self.assertEqual(list(fields[5:]),q['path']+[0]*(8-len(q['path'])))

    def test_conditional_flags_are_not_boolean_initialized_flags(self):
        case=v.fixtures()[27]
        self.assertEqual([q['flag'] for q in case['expected']['queries']],[1,1,1])
        for replacement in [True,False,0,2]:
            out=v.protocol.returned(v.expected_value(case));out['value']['q0']['flag']=replacement
            with self.assertRaises(ValueError):v.check(case,json.dumps(out))

    def test_unreachable_boundaries_and_zero_unused_queries_are_exact(self):
        case=v.fixtures()[13]
        for q,key,value in [('q0','reachable',True),('q0','flag',2),('q7','found',True),('q7','flag',False)]:
            out=v.protocol.returned(v.expected_value(case));out['value'][q][key]=value
            with self.assertRaises(ValueError):v.check(case,json.dumps(out))

    def test_every_observed_scalar_mutation_is_rejected(self):
        for case in v.fixtures():self.assertGreaterEqual(v.negative_controls(case,v.expected_value(case)),24)

    def test_hidden_effects_duplicate_keys_and_integer_none_are_rejected(self):
        case=v.fixtures()[0]
        for mutate in [lambda x:x['issued'].append(0),lambda x:x['value']['error'].__setitem__('None',1),
                       lambda x:x['value'].__setitem__('extra',True),lambda x:x.__setitem__('choices_used',False)]:
            out=v.protocol.returned(v.expected_value(case));mutate(out)
            with self.assertRaises(ValueError):v.check(case,json.dumps(out))
        out=json.dumps(v.protocol.returned(v.expected_value(case))).replace('"flag": 2','"flag": 2, "flag": 2',1)
        with self.assertRaises(ValueError):v.check(case,out)

    def test_partial_temporary_and_field_refill_queries_cover_distinct_parts(self):
        rows=v.fixtures()
        self.assertEqual([q['flag'] for q in rows[22]['expected']['queries']],[1,0,2])
        self.assertEqual(rows[7]['expected']['error'],
                         dict(phase=8, code=1, byte_offset=rows[7]['source'].index('p.a=')))

    def test_whole_move_and_empty_host_are_distinct(self):
        rows = v.moved_host_cases()
        self.assertEqual(len(rows), 23)
        for i, row in enumerate(rows, 1):
            self.assertEqual(row['id'], f'MH-{i:02}')
            self.assertEqual('error' in row['expected'], i <= 12)
            value = v.expected_value(row)
            self.assertEqual(v.check(row, json.dumps(v.protocol.returned(value))), value)
        for i, flags in [(12, [0, 1, 2]), (13, [1, 1, 2]), (14, [1, 1, 2])]:
            self.assertEqual([q['flag'] for q in rows[i]['expected']['queries']], flags)
        self.assertIn('let old=p;', rows[10]['source'])
        self.assertIn('let l=p.a;let r=p.b;', rows[12]['source'])
        self.assertEqual(rows[10]['source'].split('p.a=')[1], rows[12]['source'].split('p.a=')[1])

    def test_identity_conservation_is_not_claimed_by_move_success(self):
        case=v.fixtures()[28]
        self.assertIn('return issue()',case['source'])
        self.assertEqual(case['expected']['queries'][0]['flag'],2)
        self.assertNotIn('body_ownership_verified',case['expected'])

if __name__=='__main__':unittest.main()

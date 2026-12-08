import copy
import unittest

from compiler import verify_named_match_parser as v
from compiler.audit_match_migration import shift_packed


class MatchBoundaryTests(unittest.TestCase):
    def test_separator_changes_statement_shape(self):
        rows={c['id']:c for c in v.fixtures()}
        continued=rows['C2840']['expected']['functions'][0]['body']
        separated=rows['C2857']['expected']['functions'][0]['body']
        self.assertEqual(len(continued),1)
        self.assertEqual(continued[0]['expression']['binary'],'-')
        self.assertEqual(len(separated),2)
        self.assertEqual(separated[1]['expression']['unary'],'-')
        self.assertEqual(rows['C2861']['expected']['functions'][0]['body'][0]['expression']['binary'],'*')

    def test_only_value_arms_keep_unterminated_results(self):
        rows={c['id']:c for c in v.fixtures()}
        for cid in ['C2848','C2849','C2850','C2851','C2863']:
            self.assertEqual(rows[cid]['expected']['diagnostic']['code'],3)
        result=rows['C2852']['expected']['functions'][0]['body'][0]['value']['arms'][0]['result']
        self.assertIn('match',result)
        old_tail=rows['C2806']['expected']['functions'][0]['body'][0]['expression']['arms'][0]
        self.assertEqual(old_tail['body'],[])
        self.assertIn('match',old_tail['result'])

    def test_byte_shifts_do_not_change_type_ids_or_boolean_states(self):
        old='a'*20
        e={'data':{'matches':[[10,11,999,2,3]],'arms':[[12,2,0,True]],
                   'payloads':[],'reads':[],'locals':[],'projections':[]}}
        logs=[]
        actual=shift_packed('named-match-types',copy.deepcopy(e),[10],old,
                            old[:10]+';'+old[10:],logs,'sample','sample.json')
        self.assertEqual(actual['data']['matches'],[[11,12,999,2,3]])
        self.assertEqual(actual['data']['arms'],[[13,2,0,True]])
        self.assertEqual(len(logs),3)

    def test_dictionary_shift_leaves_packed_rows_to_schema(self):
        # The audit shifts named position keys first and packed columns by
        # schema second; the first pass must not touch bare list integers.
        from tools.migrate_match_semicolons import shift
        old='a'*20
        e={'error':{'at':15,'code':3},'data':{'matches':[[10,11,999,2,3]],'arms':[[12,2,0,True]],
           'payloads':[],'reads':[],'locals':[],'projections':[]}}
        logs=[]
        first=shift(copy.deepcopy(e),[10],logs,[])
        self.assertEqual(first['error'],{'at':16,'code':3})
        self.assertEqual(first['data'],e['data'])
        actual=shift_packed('named-match-types',first,[10],old,old[:10]+';'+old[10:],[],'sample','sample.json')
        self.assertEqual(actual['data']['matches'],[[11,12,999,2,3]])
        self.assertEqual(actual['data']['arms'],[[13,2,0,True]])

    def test_same_spelling_at_another_occurrence_is_rejected(self):
        expected=[[9,1,10,15],[9,1,30,35],[3,3,45,46]]
        expressions=[[i,k,0,[t,a,b],0,0,[0,0]] for i,(k,t,a,b) in enumerate(expected)]
        raw=[6,[[],[],[],[],expressions,[]]]
        v.check_tokens(raw,sorted(expected))
        for mutation in ['duplicate','move','kind','boolean']:
            bad=copy.deepcopy(raw)
            if mutation=='duplicate':bad[1][4].append(copy.deepcopy(bad[1][4][0]))
            if mutation=='move':bad[1][4][1][3]=[1,10,15]
            if mutation=='kind':bad[1][4][2][1]=7
            if mutation=='boolean':bad[1][4][0][3][0]=True
            with self.assertRaises(ValueError):v.check_tokens(bad,sorted(expected))


if __name__=='__main__':unittest.main()

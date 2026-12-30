import copy
import unittest
from compiler import verify_match_result_moves as v


def encode(case):
    e=case['expected']
    return [1,[[r[k] for k in ['at','transfer','join','result']] for r in e['matches']],
            [[r[k] for k in ['at','reserve','reserve_reachable','exit','result_at_reserve','result_at_exit','tail_at_reserve']] for r in e['arms']],
            [[p['kind'],p['at'],p.get('reachable',True),[[r['kind'],r['at'],r['state'],r['presence'],i] for i,r in enumerate(p['roots'])],j] for j,p in enumerate(e['points'])]]


class MatchResultMoveProtocolTests(unittest.TestCase):
    def test_only_the_normal_arm_initializes_the_result(self):
        rows = {c['id']: c for c in v.fixtures()}
        for rejected, accepted in [('C4010', 'C4040'), ('C4012', 'C4041')]:
            bad, good = rows[rejected], rows[accepted]
            self.assertEqual(bad['source'].replace(';true}', ';0}'), good['source'])
            at = bad['source'].encode().index(b'Left(_)=>')
            self.assertEqual(bad['expected'], {'error': dict(phase=5, code=19, byte_offset=at)})
            arms = {a['at']: a for a in v.normalize(encode(good))['arms']}
            normal = good['source'].encode().index(b'Right(_)=>')
            self.assertEqual([k for k, a in arms.items() if a['reserve_reachable']], [normal])
            self.assertIsNone(arms[at]['result_at_reserve'])
            self.assertEqual(arms[normal]['result_at_reserve'], 2)

    def test_changed_result_and_arm_state_facts_are_rejected(self):
        c=v.fixtures()[0];raw=encode(c)
        self.assertEqual(len(v.controls(c,raw)),13)
        for col,value in [(0,True),(1,1),(2,0),(3,True)]:
            bad=copy.deepcopy(raw);bad[1][0][col]=value
            with self.assertRaises(ValueError):v.normalize(bad)

    def test_same_source_origin_does_not_merge_different_cell_owners(self):
        raw=[1,[],[],[[3,10,True,[[3,20,2,2,1],[3,20,0,0,2]],0]]]
        self.assertEqual(len(v.normalize(raw)['points'][0]['roots']),2)
        raw[3][0][3][1][4]=1
        with self.assertRaises(ValueError):v.normalize(raw)

    def test_same_source_statement_does_not_merge_then_and_else_exits(self):
        raw=[1,[],[],[[2,10,True,[],1],[2,10,False,[],2]]]
        self.assertEqual(len(v.normalize(raw)['points']),2)
        raw[3][1][4]=1
        with self.assertRaises(ValueError):v.normalize(raw)

    def test_wrapper_retirement_and_outer_residual_probes_cannot_be_forged(self):
        c={c['id']:c for c in v.fixtures()}['C4032'];raw=encode(c);v.compare(c,raw)
        for row,col,value in [(0,2,0),(0,3,0),(0,1,0),(1,2,2),(1,3,2),(0,4,True)]:
            bad=copy.deepcopy(raw);bad[3][0][3][row][col]=value
            with self.assertRaises(ValueError):v.compare(c,bad)

    def test_unselected_reserve_is_not_initialized_and_void_has_no_slot(self):
        rows={c['id']:c for c in v.fixtures()};c=rows['C4033'];raw=encode(c);v.compare(c,raw)
        bad=copy.deepcopy(raw);bad[2][-1][4]=2
        with self.assertRaises(ValueError):v.compare(c,bad)
        void=v.normalize(encode(rows['C4036']))
        self.assertIsNone(void['matches'][0]['result'])
        self.assertTrue(void['arms'][1]['reserve_reachable'])
        self.assertIsNone(void['arms'][1]['tail_at_reserve'])

    def test_returning_refined_condition_cannot_invent_a_branch(self):
        for c in (c for c in v.fixtures() if c['id'] in {'C4037','C4038'}):
            raw=encode(c);v.compare(c,raw);raw[3][0][2]=True
            with self.assertRaises(ValueError):v.compare(c,raw)

    def test_tail_residual_is_retired_before_locals_at_b2(self):
        c={c['id']:c for c in v.fixtures()}['C4039'];raw=encode(c);v.compare(c,raw)
        for row,col,value in [(0,2,1),(0,3,2),(1,2,0),(2,2,0)]:
            bad=copy.deepcopy(raw);bad[3][1][3][row][col]=value
            with self.assertRaises(ValueError):v.compare(c,bad)


if __name__=='__main__':unittest.main()

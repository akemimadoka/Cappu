"""Finite syntax observations cannot erase predicates or their semantic boundary."""
import copy
import unittest

from compiler import verify_aggregate_parser as aggregate
from compiler import verify_tagged_parser as tagged


def sample():
    case=tagged.fixtures()[15];source=case['source'].encode()
    def token(word,after=0):
        a=source.index(word.encode(),after);return [1,a,a+len(word)]
    table=source.index(b'pub match');v=source.index(b'class V')
    old=[[[token('main'),[0,0],None,0]],[],[[0,0]],[],[[0,2,0,token('true'),0,0,[0,0]]],[]]
    fields=[[token('left'),token('i32'),0,0],[token('right'),token('i32',source.index(b'right')),0,0],
            [token('tag',v),token('u8',v),0,2],[token('payload',v),token('U',v),0,2]]
    raw=[5,old,[[3,token('U'),[0,2]],[2,token('V',v),[2,2]]],fields,[],[],[],[],[],[],[],[],[],[],
         [[1,token('invariant'),0]],[[1,token('pub',table),token('match',table),[0,2]]],
         [[token('Left',table),token('left',table)],[token('Right',table),token('right',table)]]]
    return case,raw,source


class TaggedParserTests(unittest.TestCase):
    def test_nonfinite_predicate_is_preserved_without_becoming_a_proof(self):
        case,raw,source=sample()
        self.assertEqual(case['seed_exit'],2)
        tagged.check_tree(raw,source,case['expected'])
        self.assertEqual(len(tagged.negative_controls(raw,source,case['expected'])),14)

    def test_legacy_reader_rejects_unclaimed_predicate(self):
        _,raw,source=sample()
        with self.assertRaisesRegex(ValueError,'unreferenced'):
            aggregate.read_tree([2,*raw[1:5]],source)
        observed=aggregate.read_tree([2,*raw[1:5]],source,expression_roots=[0])
        self.assertEqual(observed.pop('extra_expressions'),[{'name':'true'}])
        with self.assertRaisesRegex(ValueError,'missing or reused'):
            aggregate.read_tree([2,*raw[1:5]],source,expression_roots=[0,0])

    def test_keyword_positions_and_raw_ownership_arenas_are_observed(self):
        case,raw,source=sample()
        for mutate in (lambda r:r[14][0].__setitem__(1,copy.deepcopy(r[15][0][2])),
                       lambda r:r[9].append([0,[1,0,1],[1,1,2],[0,0]])):
            bad=copy.deepcopy(raw);mutate(bad)
            with self.assertRaises(ValueError):tagged.check_tree(bad,source,case['expected'])


if __name__=='__main__':unittest.main()

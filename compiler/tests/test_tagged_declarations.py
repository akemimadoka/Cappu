"""Declaration observations preserve mathematical values, identities and phase boundaries."""
import copy
import json
import unittest

from compiler import verify_tagged_declarations as tags
from compiler import verify_tagged_parser as syntax


class TaggedDeclarationsTests(unittest.TestCase):
    def test_integer_domains_and_signs_are_exact(self):
        cases,_=tags.fixtures()
        self.assertEqual([(r['item']['value'],r['item']['negative'])for r in cases[7]['expected']['data']['cases']],[(2147483648,True),(2147483647,False)])
        self.assertEqual(cases[9]['expected']['data']['cases'][1]['item']['value'],18446744073709551615)
        self.assertIs(cases[15]['expected']['data']['cases'][0]['item']['negative'],False)
        for case in(cases[7],cases[9]):
            for value in(False,float(case['expected']['data']['cases'][1]['item']['value'])):
                raw=tags.expected(case);raw['data']['Some']['c1']['item']['value']=value
                with self.assertRaises(ValueError):tags.check(case,json.dumps(tags.protocol.returned(raw)))

    def test_public_names_from_another_owner_cannot_replace_same_spelling(self):
        case=tags.fixtures()[0][13];raw=tags.expected(case)
        self.assertNotEqual(raw['data']['Some']['c0']['item']['name'],raw['data']['Some']['c2']['item']['name'])
        raw['data']['Some']['c2']['item']['name']=copy.deepcopy(raw['data']['Some']['c0']['item']['name'])
        with self.assertRaises(ValueError):tags.check(case,json.dumps(tags.protocol.returned(raw)))

    def test_ordinary_and_linear_member_types_remain_distinct(self):
        case=tags.fixtures()[0][37];raw=tags.expected(case)['data']['Some']
        self.assertEqual((raw['c0']['type_kind'],raw['c0']['capabilities']),(0,0))
        self.assertEqual((raw['c1']['type_kind'],raw['c1']['capabilities'],raw['c1']['first_capability']),(2,1,1))
        case=tags.fixtures()[0][12];raw=tags.expected(case)['data']['Some']
        self.assertEqual([raw[f'c{i}']['item']['member']for i in range(2)],[1,0])

    def test_seventieth_case_and_padding_are_checked(self):
        case=tags.fixtures()[1][0];raw=tags.expected(case)
        self.assertEqual(raw['data']['Some']['cases'],70)
        self.assertEqual(raw['data']['Some']['c69']['item']['member'],69)
        for index,value in(('c69',68),('c70',0.0)):
            bad=copy.deepcopy(raw);bad['data']['Some'][index]['item']['member']=value
            with self.assertRaises(ValueError):tags.check(case,json.dumps(tags.protocol.returned(bad)))

    def test_signature_and_final_constructor_checks_are_distinct(self):
        case=tags.fixtures()[0][38]
        self.assertEqual(case['seed_exit'],1)
        self.assertIn('data',case['expected'])
        self.assertEqual((case['guards']['checked']['phase'],case['guards']['checked']['code']),(8,12))
        old=syntax.fixtures()[18]
        self.assertEqual(old['guards']['signature']['at'],old['source'].encode().index(b'ensures'))
        self.assertEqual((old['guards']['checked']['phase'],old['guards']['checked']['code']),(0,0))


if __name__=='__main__':unittest.main()

import copy
import unittest

from compiler import verify_protocol as protocol
from compiler import verify_shared_queries as q
from compiler.verify_lexer import LexerFailure,fixtures


PREFIXES={'parser':dict(functions='f',parameters='p',blocks='b',statements='s',expressions='e',links='l',reference_types='r'),
          'binding':dict(functions='f',parameters='p',bindings='b',targets='t'),
          'typed':dict(nodes='n',steps='s',functions='f',parameters='p',locals='l',links='a',origins='o')}


def empty_observation(component):
    caps=dict.fromkeys(PREFIXES[component],2);data=dict.fromkeys(caps,0)
    for name,prefix in PREFIXES[component].items():
        for i in range(caps[name]):data[prefix+str(i)]=copy.deepcopy(q.padding_rows(component)[name])
    if component=='binding':data.update(source_length=0,o0=0,o1=0)
    if component=='typed':data.update(bits=32,labels=0)
    return protocol.returned({('tree' if component=='parser' else 'data'):{'Some':data},
                              ('error' if component=='typed' else 'failure'):{'None':True}}),caps


class SharedQueryProtocolTests(unittest.TestCase):
    def test_exact_padding_schema_is_checked_before_discarding_it(self):
        for component in PREFIXES:
            raw,caps=empty_observation(component);q.adapt(component,{},raw,caps)
            key='tree' if component=='parser' else 'data';prefix=next(iter(PREFIXES[component].values()))
            for bad_value in ({'None':True},{'wrong':0},True,0.0):
                bad=copy.deepcopy(raw);bad['value'][key]['Some'][prefix+'1']=bad_value
                with self.subTest(component=component,value=bad_value),self.assertRaises(LexerFailure):
                    q.adapt(component,{},bad,caps)

    def test_capacity_boolean_counts_and_missing_rows_are_rejected(self):
        for component in PREFIXES:
            raw,caps=empty_observation(component);key='tree' if component=='parser' else 'data';count=next(iter(caps))
            for invalid in (True,-1,caps[count]+1,1.0):
                bad=copy.deepcopy(raw);bad['value'][key]['Some'][count]=invalid
                with self.subTest(component=component,count=invalid),self.assertRaises(LexerFailure):q.adapt(component,{},bad,caps)
            bad=copy.deepcopy(raw);del bad['value'][key]['Some'][next(iter(PREFIXES[component].values()))+'1']
            with self.assertRaises(LexerFailure):q.adapt(component,{},bad,caps)

    def test_typed_link_names_are_not_confused_with_local_rows(self):
        raw,caps=empty_observation('typed');data=raw['value']['data']['Some'];data['links']=1;data['a0']=9
        result=q.adapt('typed',{},raw,caps)['value']['data']['Some']
        self.assertEqual(result['bits'],32)
        self.assertEqual(result['l0'],9)
        self.assertNotIn('a0',result)
        self.assertNotIn('locals',result)
        self.assertEqual(q.adapt('typed',{'control_ir':True},raw,caps),raw)

    def test_effects_and_extra_query_fields_are_rejected(self):
        raw,caps=empty_observation('binding');raw['issued']=[1]
        with self.assertRaises(LexerFailure):q.adapt('binding',{},raw,caps)
        raw,caps=empty_observation('parser');raw['value']['unexpected']=0
        with self.assertRaises(LexerFailure):q.adapt('parser',{},raw,caps)

    def test_generated_drivers_use_runtime_input_and_guard_capacity(self):
        for component in PREFIXES:
            text,caps=getattr(q,component+'_driver')(fixtures(component))
            self.assertEqual(text.count('io_read_input(&mut bytes)'),1)
            self.assertIn('>64' if component=='typed' else '> '+str(next(iter(caps.values()))) if component=='parser' else '>'+str(next(iter(caps.values()))),text)
        text,_=q.typed_driver(fixtures('typed'))
        self.assertIn('let bits=vec_get_copy(&bytes,0)',text)
        self.assertIn('typed::analyze(source,bits)',text)

    def test_heap_failure_and_control_ir_fixtures_remain_in_the_gate(self):
        parser={c['id']:c for c in fixtures('parser')};binding={c['id']:c for c in fixtures('binding')}
        self.assertEqual((parser['C18']['heap_budget'],parser['C18']['expected']['byte_offset']),(9,7))
        self.assertEqual((binding['C33']['heap_budget'],binding['C33']['expected']['diagnostic']),(12,7))
        self.assertTrue(any(c.get('control_ir') for c in fixtures('typed')))


if __name__=='__main__':unittest.main()

"""Corrupted name/constructor binding observations must not pass the oracle."""
import copy
import json
import unittest

from compiler import verify_resource_binding as v


def token(source,word,start=0,kind=1):
    at=source.index(word,start);return dict(kind=kind,start=at,end=at+len(word))


def expression(kind,t,left=0,args=None):
    return dict(kind=kind,token={'Some':t},left=left,right=0,arguments=args or dict(start=0,count=0),origin=t)


def statement(kind,item,at):
    return dict(kind=kind,item={'Some':item},byte_offset=at,name={'None':True},type_name={'None':True},then_block={'None':True},else_block={'None':True})


def call_sample():
    case=v.fixtures()[2];s=case['source'].encode();main=token(s,b'main');callee=token(s,b'helper');helper=token(s,b'helper',callee['end']);num=token(s,b'7',kind=2)
    args=dict(start=0,count=0)
    call=expression(4,token(s,b'(',callee['end'],3),left=0);call['origin']=callee
    data=dict(functions=[dict(name=main,parameters=args,result_use={'Some':0},body=0,external=False),dict(name=helper,parameters=args,result_use={'Some':1},body=1,external=False)],
              parameters=[],declarations=[],fields=[],bindings=[dict(expression=0,function=0,token=callee,kind=2,index=1)],targets=[],
              expressions=[expression(2,callee),call,expression(1,num)],statements=[statement(1,1,s.index(b'return')),statement(1,2,s.index(b'return',helper['end']))],constructors=[],initializers=[],order=[1,0])
    return case,data


def constructor_sample():
    source='type P = {x:i32};fn main(){P{x:1};}';s=source.encode()
    decl=token(s,b'P');ctor=token(s,b'P',decl['end']);field=token(s,b'x');name=token(s,b'x',field['end']);ty=token(s,b'i32');num=token(s,b'1',kind=2)
    value=expression(1,num);member=dict(name=field,type_name=ty,embedded=False,visibility=0)
    data=dict(functions=[dict(name=token(s,b'main'),parameters=dict(start=0,count=0),result_use={'None':True},body=0,external=False)],parameters=[],
              declarations=[dict(kind=1,name=decl,fields=dict(start=0,count=1),type_parameters=v.RANGE.copy())],fields=[member],bindings=[],targets=[],
              expressions=[value,expression(5,ctor,args=dict(start=0,count=1))],statements=[statement(2,1,ctor['start'])],
              constructors=[dict(expression=1,declaration=0,initializers=dict(start=0,count=1))],initializers=[dict(syntax=dict(name=name,value=0),field=member,value=value,field_index=0)],order=[0])
    case=dict(id='control',source=source,expected=dict(data=dict(functions=[dict(byte_offset=s.index(b'main'),name_end=s.index(b'main')+4,external=False,body=0,parameters=dict(start=0,count=0),result_use=None)],parameters=[],
        expressions=[[1,2,num['start'],num['end'],0,0,0,0,2,num['start'],num['end']],
                     [5,1,ctor['start'],ctor['end'],0,0,0,1,1,ctor['start'],ctor['end']]],bindings=[],targets=[],order=[s.index(b'main')],
        constructors=[dict(byte_offset=ctor['start'],declaration_byte=decl['start'],initializers=[dict(name_byte=name['start'],field_byte=field['start'],value_byte=num['start'])])])))
    return case,data


class ResourceBindingTests(unittest.TestCase):
    def test_forward_call_has_callee_first_and_one_name_binding(self):
        case,data=call_sample()
        self.assertTrue(v.protocol.exact(v.normalize(data,case['source'].encode()),case['expected']['data']))
        labels=v.negative_controls(case,data)
        self.assertIn('wrong-result-type-use',labels)
        self.assertIn('wrong-expression-token',labels)

    def test_duplicate_or_missing_name_binding_is_rejected(self):
        for duplicate in [False,True]:
            case,data=call_sample()
            if duplicate:data['bindings'].append(copy.deepcopy(data['bindings'][0]))
            else:data['bindings'].clear()
            with self.subTest(duplicate=duplicate),self.assertRaises(ValueError):v.normalize(data,case['source'].encode())

    def test_boolean_cannot_select_a_function(self):
        case,data=call_sample();data['bindings'][0]['index']=True
        with self.assertRaises(ValueError):v.normalize(data,case['source'].encode())

    def test_constructor_field_belongs_to_its_declaration(self):
        case,data=constructor_sample()
        self.assertTrue(v.protocol.exact(v.normalize(data,case['source'].encode()),case['expected']['data']))
        data['initializers'][0]['field_index']=1
        with self.assertRaises(ValueError):v.normalize(data,case['source'].encode())

    def test_initializer_value_is_the_original_expression(self):
        case,data=constructor_sample();data['initializers'][0]['syntax']['value']=1
        with self.assertRaises(ValueError):v.normalize(data,case['source'].encode())

    def test_missing_field_or_orphan_initializer_cannot_pass(self):
        for change in [lambda d:d['constructors'][0]['initializers'].__setitem__('count',0),lambda d:d['initializers'].append(copy.deepcopy(d['initializers'][0]))]:
            case,data=constructor_sample();change(data)
            with self.assertRaises(ValueError):v.normalize(data,case['source'].encode())

    def test_success_option_tag_requires_a_boolean(self):
        case,data=call_sample();flat={}
        for name,prefix,_,_,_,cap,zero in v.TABLES:
            flat[name]=len(data[name])
            for i in range(cap):flat[prefix+str(i)]=copy.deepcopy(data[name][i] if i<len(data[name]) else zero)
        raw=v.protocol.returned(dict(data={'Some':flat},error={'None':True}))
        self.assertIsNotNone(v.check(case,json.dumps(raw)))
        raw['value']['error']['None']=1
        with self.assertRaises(ValueError):v.check(case,json.dumps(raw))

    def test_observer_capacity_cannot_truncate_a_table(self):
        flat={}
        for name,prefix,_,_,_,cap,zero in v.TABLES:
            flat[name]=0
            for i in range(cap):flat[prefix+str(i)]=copy.deepcopy(zero)
        self.assertTrue(all(not row for row in v.expand(flat).values()))
        flat['bindings']=999
        with self.assertRaises(ValueError):v.expand(flat)

    def test_return_type_use_cannot_be_corrupted(self):
        case,data=call_sample();data['functions'][0]['result_use']={'Some':999}
        with self.assertRaises(ValueError):
            v.protocol.require_equal(case,v.normalize(data,case['source'].encode()),case['expected']['data'],'metadata')

    def test_integer_token_cannot_be_replaced_with_function_name(self):
        case,data=call_sample();data['expressions'][2]['token']={'Some':copy.deepcopy(data['functions'][0]['name'])}
        with self.assertRaises(ValueError):
            v.protocol.require_equal(case,v.normalize(data,case['source'].encode()),case['expected']['data'],'metadata')

    def test_unused_child_and_origin_are_not_ignored(self):
        for change in (lambda d:d['expressions'][2].__setitem__('right',1),
                       lambda d:d['expressions'][2].__setitem__('origin',copy.deepcopy(d['functions'][0]['name']))):
            case,data=call_sample();change(data)
            with self.assertRaises(ValueError):
                v.protocol.require_equal(case,v.normalize(data,case['source'].encode()),case['expected']['data'],'metadata')

    def test_function_parameter_range_must_be_preserved(self):
        case,data=call_sample();data['functions'][0]['parameters']['start']=1
        with self.assertRaises(ValueError):v.normalize(data,case['source'].encode())


if __name__=='__main__':unittest.main()

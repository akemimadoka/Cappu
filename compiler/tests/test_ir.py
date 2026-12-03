"""Checked IR observations require owning paths and initialized values."""

import copy
import unittest

from compiler import verify_ir as verifier


def sample():
    case=verifier.fixtures()[0]
    source=case['source'];data={'labels':0}
    for count,prefix,_,_,cap,zero in verifier.TABLES:
        data[count]=0
        for i in range(cap):data[prefix+str(i)]=copy.deepcopy(zero)
    for i in range(64):data['o'+str(i)]=0
    data.update(nodes=5,steps=6,places=1,functions=1,links=2,locals=1,types=8,fields=2,paths=2,constructors=1,initializers=2)
    token=lambda at,n=1:dict(kind=1,start=at,end=at+n)
    data['f0'].update(name=token(source.index('main'),4),result_type=1)
    data['l1']=1
    data['v0'].update(type_id=7)
    for i,(size,align) in enumerate([(0,1),(4,4),(1,1),(1,1),(4,4),(8,8),(0,1)]):
        data['t'+str(i)].update(declaration=1,size=size,alignment=align,copyable=True)
    data['t7'].update(kind=1,fields=dict(start=0,count=2),projections=dict(start=0,count=2),size=8,alignment=4,copyable=True)
    for i,(name,ty,offset) in enumerate([('x',1,0),('y',4,4)]):
        data['d'+str(i)].update(name=token(source.index(name)),type_id=ty,offset={'Some':offset},visibility=1)
        data['i'+str(i)].update(syntax=i,field=i,value=i)
        data['z'+str(i)]=i
    positions=[source.index('4'),source.index('7'),source.index('Pair{'),source.rindex('p.x'),source.rindex('p.x')+2]
    for i,(kind,ty) in enumerate([(1,1),(1,4),(8,7),(7,7),(9,1)]):
        data['n'+str(i)].update(kind=kind,type_id=ty,start=positions[i],end=positions[i]+(4 if i==2 else 1))
        data['o'+str(i)]=positions[3] if i==4 else positions[i]
    data['n2']['arguments']=dict(start=0,count=2)
    data['n4']['left']=3
    data['c0'].update(expression=2,type_id=7,initializers=dict(start=0,count=2))
    data['p0'].update(kind=2,path=dict(start=0,count=1),type_id=1)
    for i,(op,node,label) in enumerate(case['plan']):
        at=positions[node]
        if op==8:at=source.index('let')
        if op==5:at=source.index('return')
        data['s'+str(i)].update(op=op,node=node,label=label,byte_offset=at)
    return case,data


class CheckedIRObservations(unittest.TestCase):
    def test_hand_written_owner_and_plan_replay(self):
        case,data=sample()
        self.assertEqual(verifier.replay(case,verifier.validate(case,data))['result'],case['expected'])

    def test_corruption_controls_do_not_rely_on_the_golden_plan(self):
        self.assertEqual(len(verifier.negative_controls(*sample())),8)

    def test_struct_copy_metadata_is_checked(self):
        case,data=sample();data['t7']['copyable']=False
        with self.assertRaisesRegex(ValueError,'Copy composition'):
            verifier.validate(case,data)

    def test_cloned_static_evaluation_is_rejected_without_a_golden_plan(self):
        case,data=sample();case={**case,'plan':None}
        for i in range(data['steps'],0,-1):data['s'+str(i)]=copy.deepcopy(data['s'+str(i-1)])
        data['steps']+=1
        with self.assertRaisesRegex(ValueError,'duplicate static evaluation'):
            verifier.validate(case,data)

    def test_projection_cannot_use_another_same_typed_place(self):
        case,data=sample();case={**case,'plan':None,'source':case['source'].replace('y:u32','y:i32').replace('return p.x;','return p.x+p.y;'),'expected':dict(status='returned',value=11)}
        source=case['source'];data.update(nodes=8,steps=8,places=2)
        data['n1']['type_id']=data['d1']['type_id']=1
        at=source.rindex('p.y')
        data['n5'].update(kind=7,type_id=7,start=at,end=at+1)
        data['n6'].update(kind=9,type_id=1,left=5,index=1,start=at+2,end=at+3)
        data['n7'].update(kind=3,type_id=1,operator=1,left=4,right=6,start=at-1,end=at)
        data['o5']=data['o6']=at;data['o7']=source.rindex('p.x')
        data['p1'].update(kind=2,path=dict(start=1,count=1),type_id=1)
        data['s5'].update(op=11,node=6,label=1,byte_offset=at+2)
        data['s6'].update(op=1,node=7,byte_offset=at-1)
        data['s7'].update(op=5,node=7,byte_offset=source.index('return'))
        verifier.replay(case,verifier.validate(case,data))
        data['s5']['label']=0
        with self.assertRaisesRegex(ValueError,'another expression place'):
            verifier.validate(case,data)


if __name__=='__main__':unittest.main()

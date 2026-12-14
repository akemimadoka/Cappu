"""Observe and independently replay move-checked aggregate IR; no user C backend."""

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD
from compiler.verify_aggregate_typing import NODE, LOCAL, CONSTRUCTOR, INITIALIZER
from compiler.verify_types import ZERO as TYPE_ZERO
from compiler.verify_typed import OPS, INTS, bounds

FIXTURES = ROOT / 'compiler/fixtures/aggregate-layout/ir.json'
STEP = dict(op=0,node=0,function=0,label=0,byte_offset=0)
SPAN = dict(start=0,count=0)
TOKEN = dict(kind=0,start=0,end=0)
PLACE = dict(kind=0,root=0,parent=0,path=SPAN,type_id=0)
FUNCTION = dict(name=TOKEN,parameters=SPAN,result_type=0,body=0)
PARAMETER = dict(name=TOKEN,type_id=0)
# count, prefix, Cappu type, accessor, capacity, zero record
TABLES = [
 ('nodes','n','typed::Node','node',64,NODE),('steps','s','typed::Step','instruction',128,STEP),
 ('places','p','ir::Place','place',32,PLACE),('functions','f','bind::Signature','function',8,FUNCTION),
 ('parameters','a','bind::Parameter','parameter',16,PARAMETER),('links','l','usize','argument',128,0),
 ('locals','v','typed::Local','local',16,LOCAL),('types','t','types::Type','type_info',16,TYPE_ZERO['types']),
 ('fields','d','types::Field','field',32,TYPE_ZERO['fields']),('paths','z','usize','path_step',128,0),
 ('constructors','c','bind::Constructor','constructor',16,CONSTRUCTOR),
 ('initializers','i','bind::Initializer','initializer',32,INITIALIZER)]


def require(value, message):
    if not value:
        raise ValueError(message)


def driver():
    token='lex::Token{kind:0,start:0,end:0}'
    span='parser::Range{start:0,count:0}'
    zeros={
     'nodes':'typed::Node{kind:0,type_id:0,operator:0,index:0,scope:0,left:0,right:0,arguments:'+span+',start:0,end:0}',
     'steps':'typed::Step{op:0,node:0,function:0,label:0,byte_offset:0}',
     'places':'ir::Place{kind:0,root:0,parent:0,path:'+span+',type_id:0}',
     'functions':'bind::Signature{name:'+token+',parameters:'+span+',result_type:0,body:0}',
     'parameters':'bind::Parameter{name:'+token+',type_id:0}', 'links':'0','paths':'0',
     'locals':'typed::Local{statement:0,function:0,type_id:0}',
     'types':'types::Type{kind:0,declaration:0,fields:'+span+',projections:'+span+',size:0,alignment:0,copyable:false}',
     'fields':'types::Field{name:'+token+',type_id:0,offset:None,embedded:false,visibility:0}',
     'constructors':'bind::Constructor{expression:0,type_id:0,initializers:'+span+'}',
     'initializers':'bind::Initializer{syntax:0,field:0,value:0}'}
    fields=['labels:usize'];values=['labels:ir::label_count(&p)'];helpers=[];limits=[]
    for count,prefix,ty,accessor,cap,_ in TABLES:
        counter='step_count' if count=='steps' else count[:-1]+'_count'
        fields.append(count+':usize');values.append(count+':ir::'+counter+'(&p)')
        limits.append('ir::'+counter+'(&p)>'+str(cap))
        helpers.append(f'fn q_{prefix}(p:&ir::Program,i:usize)->{ty}{{if i<ir::{counter}(p){{return ir::{accessor}(p,i);}}return {zeros[count]};}}')
        for i in range(cap):
            fields.append(f'{prefix}{i}:{ty}');values.append(f'{prefix}{i}:q_{prefix}(&p,{i})')
    helpers.append('fn origin(p:&ir::Program,i:usize)->usize{if i<ir::node_count(p){return ir::origin(p,i);}return 0;}')
    for i in range(64):fields.append(f'o{i}:usize');values.append(f'o{i}:origin(&p,{i})')
    return ('import compiler::ir as ir;import compiler::typed as typed;import compiler::source as text;'
            'import compiler::parser as parser;import compiler::lexer as lex;import compiler::bind as bind;import compiler::types as types;'
            +''.join(helpers)+'type Data = {'+','.join(fields)+'};type Output = {data:Option<Data>,error:Option<typed::Diagnostic>};'
            'fn failed(code:u8)->Output{return Output{data:None,error:Some(typed::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            'fn main()->Output{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failed(status);}'
            'match text::from_bytes(bytes){Err(_)=>{return failed(254);},Ok(source)=>{match ir::analyze(source,64){'
            'Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{if '+'||'.join(limits)+'{return failed(253);}'
            'return Output{data:Some(Data{'+','.join(values)+'}),error:None};},}},};}')


def fixtures():
    from compiler.verify_aggregate_reference import fixtures as originals
    data=protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data['schema']) is int and data['schema']==1 and data['component']=='aggregate-ir','wrong IR manifest')
    original=originals()
    require(data['references']==[c['id'] for c in original] and list(data['rejections'])==[f'C{i}' for i in range(343,357)],'wrong IR references')
    require([c['id'] for c in data['cases']]==[f'C{i}' for i in range(555,563)],'wrong new IR cases')
    result=[]
    for c in original+data['cases']:
        result.append({**c,'diagnostic':data['rejections'].get(c['id']),
                       'plan':data['plans'].get(c['id']), 'calls':c.get('calls',data['calls'].get(c['id']))})
    return result


def numeric(value,key=''):
    if isinstance(value,dict):
        for k,v in value.items():numeric(v,k)
    elif type(value) is bool:
        require(key in {'copyable','embedded','None'},'boolean numeric IR field')
    else:require(type(value) is int and value>=0,'invalid numeric IR field')


def validate(case,data):
    source=case['source'].encode();numeric(data)
    names={'labels'};tables={}
    for count,prefix,_,_,cap,zero in TABLES:
        names.add(count);require(data[count]<=cap,'IR observation capacity exceeded')
        tables[count]=[]
        for i in range(cap):
            k=prefix+str(i);names.add(k)
            if i<data[count]:
                require(type(data[k]) is type(zero),'wrong IR record type')
                if isinstance(zero,dict):require(set(data[k])==set(zero),'wrong IR record fields')
                tables[count].append(data[k])
            else:require(protocol.exact(data[k],zero),'nonzero unused IR row')
    origins=[]
    for i in range(64):
        k='o'+str(i);names.add(k)
        if i<data['nodes']:origins.append(data[k])
        else:require(data[k]==0,'nonzero unused origin')
    require(set(data)==names,'wrong IR query fields')
    ns,ts,fs,ps=tables['nodes'],tables['types'],tables['fields'],tables['places']
    funcs,params,locals_=tables['functions'],tables['parameters'],tables['locals']
    require(len(ts)>=7 and funcs,'missing primitive or function metadata')
    def span(value,rows):
        require(set(value)=={'start','count'} and value['start']+value['count']<=len(rows),'IR range outside table')
        return rows[value['start']:value['start']+value['count']]
    def word(token):
        require(set(token)==set(TOKEN) and token['kind']==1 and 0<=token['start']<token['end']<=len(source),'invalid IR name token')
        return source[token['start']:token['end']].decode('ascii')
    for i,t in enumerate(ts):
        require(type(t['copyable']) is bool and t['alignment'] in {1,4,8} and t['size']%t['alignment']==0,'invalid IR layout')
        children=span(t['fields'],fs)
        if i<7:
            size,align=[(0,1),(4,4),(1,1),(1,1),(4,4),(8,8),(0,1)][i]
            require(t['kind']==0 and not children and t['size']==size and t['alignment']==align and t['copyable'],'wrong primitive layout')
        else:
            require(t['kind'] in {1,2},'wrong aggregate kind')
            offset=0;align=1;copyable=t['kind']==1
            for f in children:
                require(f['type_id']<i and f['type_id']!=6,'cyclic or invalid field type')
                child=ts[f['type_id']];align=max(align,child['alignment'])
                offset=(offset+child['alignment']-1)//child['alignment']*child['alignment']
                expected={'None':True} if child['size']==0 else {'Some':offset}
                require(protocol.exact(f['offset'],expected),'wrong physical IR field offset')
                offset+=child['size'];copyable=copyable and child['copyable']
            offset=(offset+align-1)//align*align
            require((t['size'],t['alignment'],t['copyable'])==(offset,align,copyable),'aggregate layout/Copy composition differs')
    for f in fs:
        word(f['name']);require(f['type_id']<len(ts) and type(f['embedded']) is bool and f['visibility'] in {1,2},'invalid IR field')
    occupied=[]
    for f in funcs:
        word(f['name']);span(f['parameters'],params)
        occupied+=list(range(f['parameters']['start'],f['parameters']['start']+f['parameters']['count']))
        require(f['result_type']<len(ts) and f['result_type']!=6,'invalid function result')
    require(sorted(occupied)==list(range(len(params))),'parameter table not partitioned')
    for p in params:word(p['name']);require(p['type_id']<len(ts) and p['type_id']!=6,'invalid parameter type')
    for l in locals_:require(l['function']<len(funcs) and l['type_id']<len(ts) and l['type_id']!=6,'invalid local identity')
    projection_nodes=[];magnitudes=set();ctor_names={}
    for i,n in enumerate(ns):
        k=n['kind'];ty=n['type_id'];require(1<=k<=13 and ty<len(ts) and 0<=origins[i]<=n['start']<n['end']<=len(source),'invalid IR node identity/span')
        if k in {1,13}:
            raw=source[n['start']:n['end']];require(raw.isdigit() and ty in INTS,'bad integer token')
            hi=bounds(ty,64)[1]+(1 if k==13 and ty==1 else 0);require(int(raw)<=hi,'integer outside resolved bounds')
        elif k==2:
            require(n['scope']<len(funcs),'bad parameter scope');r=funcs[n['scope']]['parameters']
            require(n['index']<r['count'] and params[r['start']+n['index']]['type_id']==ty,'bad parameter read')
        elif k==3:
            require(n['left']<i and n['right']<i and n['operator'] in OPS,'bad binary graph')
            op=n['operator'];a=ns[n['left']]['type_id'];b=ns[n['right']]['type_id']
            require(a==b and source[n['start']:n['end']].decode()==OPS[op],'bad binary identity')
            allowed={2} if op>=12 else ({2}|INTS if op in {6,7} else INTS)
            require(a in allowed and ty==(2 if op>=6 else a),'bad binary typing')
        elif k==4:
            require(n['index']<len(funcs) and n['left']<i and ns[n['left']]['kind']==6 and ns[n['left']]['index']==n['index'],'bad call target')
            f=funcs[n['index']];args=span(n['arguments'],tables['links']);param=span(f['parameters'],params)
            require(ty==f['result_type'] and len(args)==len(param),'bad call signature')
            require(all(a<i and ns[a]['type_id']==p['type_id'] for a,p in zip(args,param)),'bad call argument')
        elif k==5:require(ty==2 and n['index'] in {0,1} and source[n['start']:n['end']]==(b'true' if n['index'] else b'false'),'bad boolean')
        elif k==6:require(ty==6 and n['index']<len(funcs),'bad function descriptor')
        elif k==7:require(n['index']<len(locals_) and locals_[n['index']]['type_id']==ty and locals_[n['index']]['function']==n['scope'],'bad local read')
        elif k==8:
            require(ty>=7 and n['index']<len(tables['constructors']),'bad constructor identity');c=tables['constructors'][n['index']]
            require(c['expression']==i and c['type_id']==ty and c['initializers']==n['arguments'],'detached constructor')
            ins=span(c['initializers'],tables['initializers']);r=ts[ty]['fields']
            require(sorted(x['field'] for x in ins)==list(range(r['start'],r['start']+r['count'])),'constructor is not a field bijection')
            require(all(x['value']<i and ns[x['value']]['type_id']==fs[x['field']]['type_id'] for x in ins),'bad initializer type')
            ctor_names[source[n['start']:n['end']].decode()]=ty
        elif k==9:require(n['left']<i,'non-topological projection');projection_nodes.append(i)
        elif k==10:require(n['left']<i and n['operator'] in {1,2} and ty==(1 if n['operator']==1 else 2) and ns[n['left']]['type_id']==ty,'bad unary type')
        elif k==11:require(ty==0,'unit is not void')
        elif k==12:
            require(n['left']<i and ns[n['left']]['kind']==13 and ns[n['left']]['type_id']==ty and n['left'] not in magnitudes,'bad folded negative')
            require(source[n['start']:n['end']]==b'-','folded negative lost its operator token')
            child=ns[n['left']];require(ty==1 or int(source[child['start']:child['end']])==0,'nonzero unsigned negative')
            magnitudes.add(n['left'])
    require(magnitudes=={i for i,n in enumerate(ns) if n['kind']==13},'orphan negative magnitude')
    require(len(ps)==len(projection_nodes),'projection place count differs');by_node={n:i for i,n in enumerate(projection_nodes)}
    for i,p in enumerate(ps):
        n=ns[projection_nodes[i]];base=ns[n['left']]
        require(p['kind'] in {1,2,3} and p['type_id']==n['type_id'],'bad place identity')
        if base['kind']==9:
            expected=by_node[n['left']];require(p['parent']==expected+1 and expected<i,'bad parent place')
            prev=ps[expected];require((p['kind'],p['root'])==(prev['kind'],prev['root']),'detached place root');current=prev['type_id']
        else:
            require(p['parent']==0,'spurious parent place')
            if base['kind']==2:
                root=funcs[base['scope']]['parameters']['start']+base['index'];kind=1
            elif base['kind']==7:root=base['index'];kind=2
            else:root=n['left'];kind=3
            require((p['kind'],p['root'])==(kind,root),'wrong canonical place root');current=base['type_id']
        path=span(p['path'],tables['paths']);require(path,'empty field path')
        for field in path:
            require(current>=7 and field in range(ts[current]['fields']['start'],ts[current]['fields']['start']+ts[current]['fields']['count']),'foreign field path')
            current=fs[field]['type_id']
        require(current==p['type_id'] and word(fs[path[-1]]['name'])==source[n['start']:n['end']].decode(),'wrong field endpoint')
    for schema in case.get('layouts',[]):
        require(schema['type'] in ctor_names,'missing frozen layout constructor');t=ts[ctor_names[schema['type']]]
        observed=[{'name':word(f['name']),'offset':f['offset'].get('Some')} for f in span(t['fields'],fs)]
        require(protocol.exact(dict(type=schema['type'],size=t['size'],align=t['alignment'],fields=observed),schema),'frozen IR layout differs')
    if case.get('plan') is not None:
        require([[s[k] for k in ('op','node','label')] for s in tables['steps']]==case['plan'],'hand-written instruction plan differs')
    groups=[[] for _ in funcs];last=0;labels=set();evaluated=set();guarded=set()
    for s in tables['steps']:
        require(last<=s['function']<len(funcs) and 1<=s['op']<=12 and s['byte_offset']<len(source),'bad instruction identity')
        last=s['function'];groups[last].append(s)
        # Nodes are source-expression identities in this lowering. A loop may
        # revisit one Step dynamically, but may not contain a cloned evaluate.
        # A logical guard defines its result before the optional op1 update.
        if s['op'] in {1,11}:
            require(s['node'] not in evaluated,'duplicate static evaluation')
            evaluated.add(s['node'])
        elif s['op'] in {2,3}:
            require(s['node'] not in guarded,'duplicate static logical guard')
            guarded.add(s['node'])
        if s['op']==4:require(s['label'] not in labels,'duplicate CFG label');labels.add(s['label'])
    require(labels==set(range(data['labels'])),'label table differs')
    tables['origins']=origins;tables['projection_nodes']=projection_nodes
    for f,group in enumerate(groups):definitions(tables,group,f)
    tables['groups']=groups
    return tables


def definitions(t,steps,function):
    ns,ps=t['nodes'],t['places'];func=t['functions'][function];r=func['parameters']
    labels={s['label']:i for i,s in enumerate(steps) if s['op']==4};require(steps,'empty function IR')
    initial=(frozenset(),frozenset(),frozenset(range(r['start'],r['start']+r['count'])),frozenset())
    incoming={0:initial};queue=[0]
    def copyable(i):return t['types'][ns[i]['type_id']]['copyable']
    while queue:
        pc=queue.pop();state=[set(x) for x in incoming[pc]];defs,locals_,params,owned=state;s=steps[pc];op=s['op'];i=s['node']
        def use(n,consume=False):
            require(n in defs,'operand is not defined on every path')
            if not copyable(n):
                require(n in owned,'IR uses a consumed owned temporary')
                if consume:owned.remove(n)
        def place(p):
            require(p['kind']!=1 or p['root'] in params,'projection of moved parameter')
            require(p['kind']!=2 or p['root'] in locals_,'projection of uninitialized or moved local')
            if p['kind']==3:use(p['root'])
        if op==1:
            require(i<len(ns) and ns[i]['kind'] not in {6,9,13},'non-evaluable node emitted')
            n=ns[i];k=n['kind']
            if k==2:
                parameter=func['parameters']['start']+n['index'];require(n['scope']==function and parameter in params,'moved parameter read')
                if not copyable(i):params.remove(parameter)
            elif k==7:
                require(n['scope']==function and n['index'] in locals_,'uninitialized or moved local read')
                if not copyable(i):locals_.remove(n['index'])
            elif k==3:use(n['left']);use(n['right'])
            elif k==4:
                for x in t['links'][n['arguments']['start']:n['arguments']['start']+n['arguments']['count']]:use(x,True)
            elif k==8:
                for x in t['initializers'][n['arguments']['start']:n['arguments']['start']+n['arguments']['count']]:use(x['value'],True)
            elif k==10:use(n['left'])
            defs.add(i)
            if not copyable(i):owned.add(i)
        elif op in {2,3}:
            n=ns[i];require(n['kind']==3 and n['operator']==(12 if op==2 else 13),'bad logical guard');use(n['left']);defs.add(i)
        elif op in {5,7,8,9,12}:
            use(i,op in {5,7,8,12})
            if op==5:require(ns[i]['type_id']==func['result_type'],'bad return type')
            if op==8:
                require(s['label']<len(t['locals']) and t['locals'][s['label']]['function']==function and t['locals'][s['label']]['type_id']==ns[i]['type_id'],'bad local store');locals_.add(s['label'])
            if op==9:require(ns[i]['type_id']==2,'branch is not boolean')
            if op==12:
                require(s['label']<len(ps),'bad field store place');p=ps[s['label']];place(p)
                require(p['kind']==2 and p['type_id']==ns[i]['type_id'],'field store type/root differs')
                require(t['origins'][t['projection_nodes'][s['label']]]==s['byte_offset'],'field store detached from its source target')
        elif op==6:require(func['result_type']==0,'void return in valued function')
        elif op==11:
            require(i<len(ns) and ns[i]['kind']==9 and s['label']<len(ps),'bad projection instruction');p=ps[s['label']];place(p)
            require(t['projection_nodes'][s['label']]==i,'projection instruction uses another expression place')
            require(p['type_id']==ns[i]['type_id'] and copyable(i),'projection copies a non-Copy value');defs.add(i)
        successors=[]
        if op not in {5,6}:
            if op in {2,3,9,10}:
                require(s['label'] in labels,'cross-function or absent jump label');successors.append(labels[s['label']])
            if op!=10:require(pc+1<len(steps),'function falls off IR');successors.append(pc+1)
        after=tuple(frozenset(x) for x in state)
        for target in successors:
            next_=after if target not in incoming else tuple(a&b for a,b in zip(incoming[target],after))
            if target not in incoming or next_!=incoming[target]:incoming[target]=next_;queue.append(target)
    require(len(incoming)==len(steps),'unreachable instruction emitted')


class Trap(Exception):
    def __init__(self,at):self.at=at


def replay(case,t):
    ns=t['nodes'];ts=t['types'];source=case['source'].encode();calls=[];remaining=100000
    missing=object()
    def name(token):return source[token['start']:token['end']].decode()
    def execute(function,arguments):
        nonlocal remaining
        f=t['functions'][function];calls.append(name(f['name']));r=f['parameters'];params=dict(zip(range(r['start'],r['start']+r['count']),arguments));locals_={};values={}
        group=t['groups'][function];labels={s['label']:i for i,s in enumerate(group) if s['op']==4};pc=0
        def take(i,consume=True):
            value=values.get(i,missing);require(value is not missing,'replay uses absent temporary')
            if ts[ns[i]['type_id']]['copyable']:return copy.deepcopy(value)
            if consume:values[i]=missing
            return value
        def root(p):
            if p['kind']==1:value=params.get(p['root'],missing)
            elif p['kind']==2:value=locals_.get(p['root'],missing)
            else:value=take(p['root'],False)
            require(value is not missing,'replay observes moved root')
            chain=[];current=p
            while True:
                chain.append(current)
                if not current['parent']:break
                current=t['places'][current['parent']-1]
            fields=[]
            for q in reversed(chain):fields+=t['paths'][q['path']['start']:q['path']['start']+q['path']['count']]
            return value,fields
        while True:
            remaining-=1;require(remaining>=0,'IR replay fuel exhausted');s=group[pc];op=s['op'];i=s['node']
            if op==1:
                n=ns[i];k=n['kind'];ty=n['type_id']
                if k==1:value=int(source[n['start']:n['end']])
                elif k==2:
                    slot=r['start']+n['index'];value=params.get(slot,missing);require(value is not missing,'replay moved parameter read')
                    if ts[ty]['copyable']:value=copy.deepcopy(value)
                    else:params[slot]=missing
                elif k==7:
                    value=locals_.get(n['index'],missing);require(value is not missing,'replay moved local read')
                    if ts[ty]['copyable']:value=copy.deepcopy(value)
                    else:locals_[n['index']]=missing
                elif k==5:value=bool(n['index'])
                elif k==11:value=None
                elif k==12:
                    child=ns[n['left']];value=-int(source[child['start']:child['end']])
                elif k==10:
                    child=take(n['left']);value=not child if n['operator']==2 else -child
                    if n['operator']==1 and not bounds(ty,64)[0]<=value<=bounds(ty,64)[1]:raise Trap(t['origins'][i])
                elif k==3:
                    a,b=take(n['left']),take(n['right']);operator=n['operator']
                    if operator>=6:value={6:lambda:a==b,7:lambda:a!=b,8:lambda:a<b,9:lambda:a<=b,10:lambda:a>b,11:lambda:a>=b,12:lambda:a and b,13:lambda:a or b}[operator]()
                    else:
                        if operator in {4,5}:
                            if b==0:raise Trap(t['origins'][i])
                            q=abs(a)//abs(b)*(-1 if (a<0)!=(b<0) else 1)
                            value=q if operator==4 else a-q*b
                            if a==-(2**31) and b==-1 and ty==1:raise Trap(t['origins'][i])
                        else:value={1:lambda:a+b,2:lambda:a-b,3:lambda:a*b}[operator]()
                        if not bounds(ty,64)[0]<=value<=bounds(ty,64)[1]:raise Trap(t['origins'][i])
                elif k==4:value=execute(n['index'],[take(x) for x in t['links'][n['arguments']['start']:n['arguments']['start']+n['arguments']['count']]])
                elif k==8:
                    supplied={x['field']:take(x['value']) for x in t['initializers'][n['arguments']['start']:n['arguments']['start']+n['arguments']['count']]};fields=ts[ty]['fields']
                    value={name(t['fields'][x]['name']):supplied[x] for x in range(fields['start'],fields['start']+fields['count'])}
                else:raise ValueError('unknown evaluated IR node')
                values[i]=value
            elif op in {2,3}:
                value=take(ns[i]['left']);values[i]=value
                if (op==2 and not value) or (op==3 and value):pc=labels[s['label']];continue
            elif op==4:pass
            elif op==5:return take(i)
            elif op==6:return None
            elif op==7:take(i)
            elif op==8:locals_[s['label']]=take(i)
            elif op==9:
                if not take(i):pc=labels[s['label']];continue
            elif op==10:pc=labels[s['label']];continue
            elif op==11:
                value,path=root(t['places'][s['label']])
                for x in path:value=value[name(t['fields'][x]['name'])]
                values[i]=copy.deepcopy(value)
            elif op==12:
                value=take(i);owner,path=root(t['places'][s['label']])
                for x in path[:-1]:owner=owner[name(t['fields'][x]['name'])]
                owner[name(t['fields'][path[-1]]['name'])]=value
            pc+=1
    entry=next(i for i,f in enumerate(t['functions']) if name(f['name'])=='main')
    try:result={'status':'returned','value':execute(entry,[])}
    except Trap as error:result={'status':'trapped','code':'E4010','byte_offset':error.at}
    require(protocol.exact(result,case['expected']),'IR replay differs from frozen result or Trap')
    if case.get('calls') is not None:require(calls==case['calls'],'IR replay call order differs')
    return {'result':result,'calls':calls}


def negative_controls(case,data):
    # The mutations must exercise semantic validation, not just golden plans.
    case={**case,'plan':None}
    path=data['p0']['path']['start']
    changes=[('boolean-node-type',lambda v:v['n0'].__setitem__('type_id',True)),
      ('evaluate-projection-as-value',lambda v:v['s4'].__setitem__('op',1)),
      ('foreign-field-path',lambda v:v.__setitem__('z'+str(path),v['fields'])),
      ('foreign-local-root',lambda v:v['p0'].__setitem__('root',v['locals'])),
      ('missing-local-initialization',lambda v:v['s3'].__setitem__('op',7)),
      ('constructor-before-operands',lambda v:v.__setitem__('s0',copy.deepcopy(v['s2']))),
      ('duplicate-constructor-field',lambda v:v['i1'].__setitem__('field',v['i0']['field'])),
      ('nonzero-unused-node',lambda v:v['n63'].__setitem__('kind',1))]
    for name,change in changes:
        bad=copy.deepcopy(data);change(bad)
        try:validate(case,bad)
        except (ValueError,KeyError,IndexError,TypeError):continue
        raise ValueError(name+' was accepted')
    return [name for name,_ in changes]


def store_control(case,data):
    steps=[data['s'+str(i)] for i in range(data['steps'])]
    at=next(i for i,s in enumerate(steps) if s['op']==12)
    original=data['p'+str(steps[at]['label'])]
    other=next(i for i in range(data['places']) if i!=steps[at]['label'] and
               all(data['p'+str(i)][k]==original[k] for k in ('kind','root','type_id')))
    bad=copy.deepcopy(data);bad['s'+str(at)]['label']=other
    try:validate({**case,'plan':None},bad)
    except ValueError as error:
        require('source target' in str(error),'store mutation failed for an unrelated reason')
        return 'store-target-provenance'
    raise ValueError('store through another expression place was accepted')


def duplicate_call_control(case,data):
    at=next(i for i in range(data['steps']) if data['s'+str(i)]['op']==1 and
            data['n'+str(data['s'+str(i)]['node'])]['kind']==4)
    bad=copy.deepcopy(data)
    for i in range(data['steps'],at,-1):bad['s'+str(i)]=copy.deepcopy(bad['s'+str(i-1)])
    bad['steps']+=1
    try:validate({**case,'plan':None},bad)
    except ValueError as error:
        require('duplicate static evaluation' in str(error),'duplicate call failed for an unrelated reason')
        return 'duplicate-call-'+case['id']
    raise ValueError('duplicated source call evaluation was accepted')


def accept(recorder,compiler,cc,result):
    if struct.calcsize('P')!=8:
        from verify import Failure
        raise Failure('unsupported_target','aggregate IR acceptance requires a 64-bit host',incomplete=True)
    result.update(status='incomplete',aggregate_ir_verified=False,aggregate_codegen_verified=False,native_user_programs_verified=False,cases=[])
    root=recorder.directory/'ir';root.mkdir();(root/'main.cappu').write_text(driver(),encoding='utf-8',newline='\n')
    manifest=root/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8',newline='\n')
    binary=root/('query.exe' if os.name=='nt' else 'query');recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc, *QUERY_BUILD],kind='native_build_failure')
    standalone=root/'standalone';standalone.mkdir();copied=standalone/binary.name;shutil.copy2(binary,copied)
    result.update(binary_sha256=digest(copied),c_sha256=digest(binary.with_suffix('.c')))
    for case in fixtures():
        folder=root/case['id'];folder.mkdir();source=folder/'input.cappu';source.write_text(case['source'],encoding='utf-8',newline='\n')
        row={'id':case['id'],'status':'incomplete','source_sha256':digest(source)};result['cases'].append(row);observed=[]
        for mode,command in [('vm',[compiler,'run',manifest]),('native',[copied])]:
            output=recorder.run([*command,'--input',source,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''} if mode=='native' else None)
            (folder/(mode+'.json')).write_text(output,encoding='utf-8',newline='\n');decoded=protocol.decode(output)
            require(protocol.exact(decoded,protocol.returned(decoded.get('value'))),'wrong aggregate IR protocol');value=decoded['value']
            require(set(value)=={'data','error'},'wrong IR query wrapper')
            if case['expected']['status']=='rejected':
                e=case['diagnostic'];require(protocol.exact(value,{'data':{'None':True},'error':{'Some':{'phase':e['phase'],'code':e['code'],'position':position(source.read_bytes(),e['byte_offset'])}}}),'wrong pre-IR diagnostic')
            else:
                require(protocol.exact(value['error'],{'None':True}) and set(value['data'])=={'Some'},'expected move-checked IR')
                tables=validate(case,value['data']['Some']);row['replay']=replay(case,tables)
                if mode=='native' and case['id']=='C321':result['negative_controls']=negative_controls(case,value['data']['Some'])
                if mode=='native' and case['id']=='C330':result['negative_controls'].append(store_control(case,value['data']['Some']))
                if mode=='native' and case['id'] in {'C323','C326'}:result['negative_controls'].append(duplicate_call_control(case,value['data']['Some']))
            observed.append(decoded)
        require(protocol.exact(*observed),'VM/native checked IR differ');row.update(status='passed',output_sha256=digest(folder/'native.json'))
    boundary=root/'owner-boundary';boundary.mkdir();(boundary/'main.cappu').write_text('import compiler::ir as ir;import compiler::typed as typed;fn bad(p:typed::ResolvedTypes){let _=ir::lower(p);}fn main(){}',encoding='utf-8',newline='\n')
    manifest=boundary/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8',newline='\n')
    binary=boundary/('must-not-exist.exe' if os.name=='nt' else 'must-not-exist')
    for command in [[compiler,'check',manifest],[compiler,'build',manifest,'-o',binary,'--cc',cc, *QUERY_BUILD]]:
        output=recorder.run(command,expected=1);require('E2001' in output and 'ResolvedTypes' in output and 'moves::Program' in output,'unchecked owner entered IR lowering')
        require(not binary.exists() and not binary.with_suffix('.c').exists(),'unchecked owner produced output')
    result.update(status='passed',aggregate_ir_verified=True,owner_boundary='passed')


def main(argv=None):
    import verify
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--cappu',required=True,type=Path);parser.add_argument('--cc');parser.add_argument('--output',type=Path);parser.add_argument('--timeout',type=float,default=600);args=parser.parse_args(argv)
    if args.timeout<=0:parser.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler),aggregate_ir_manifest_sha256=digest(FIXTURES),aggregate_ir={})
        accept(ctx.recorder,compiler,ctx.cc,ctx.report['aggregate_ir'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        directory=(args.output or ROOT/'build/aggregate-ir'/uuid.uuid4().hex).resolve()
        report=verify.run_gates(directory,args.timeout,gates=(verify.Gate('aggregate-ir',run,tools=('cc',)),),complete_acceptance=False)
    except (OSError,ValueError) as error:
        print(f'verification[incomplete]: {error}',file=sys.stderr);return 2
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print(f"Aggregate IR {report['status']} (scoped): {directory/'report.json'}",flush=True)
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]

if __name__=='__main__':raise SystemExit(main())

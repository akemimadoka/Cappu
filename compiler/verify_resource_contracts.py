"""Verify fixed ownership signature contracts, never body ownership or code generation."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler import verify_resource_storage as storage
from compiler.verify_lexer import COMPILER_MANIFEST,digest,position, QUERY_BUILD
from compiler.verify_query_batch import vm_queries

FIXTURES=ROOT/'compiler/fixtures/resource-cleanup/contracts.json'
NONE={'None':True};RANGE=dict(start=0,count=0)
FUNCTION=dict(inputs=RANGE,outputs=RANGE,explicit=False,at=0)
LEAF=dict(function=0,kind=0,parameter=0,type_id=0,path=RANGE,consumed=RANGE,destination=NONE,at=0)
CAPABILITY=dict(concept_id=0,at=0)
META=('types','parameters','values','places')
TABLES=[('functions','f','r::Function','function_count','function',16,FUNCTION),
        ('leaves','l','r::Leaf','leaf_count','leaf',32,LEAF),
        ('paths','p','usize','path_count','path_step',128,0),
        ('consumed','c','r::Capability','consumed_count','consumed',128,CAPABILITY)]

def require(ok,message):
    if not ok:raise ValueError(message)


def driver(bits=64,compact=False):
    rg='parser::Range{start:0,count:0}'
    zeros=dict(functions='r::Function{inputs:'+rg+',outputs:'+rg+',explicit:false,at:0}',
               leaves='r::Leaf{function:0,kind:0,parameter:0,type_id:0,path:'+rg+',consumed:'+rg+',destination:None,at:0}',
               paths='0',consumed='r::Capability{concept_id:0,at:0}')
    fields=[k+':usize' for k in META]
    values=[k+':r::'+get+'(p)' for k,get in zip(META,('type_count','parameter_count','value_count','place_count'))]
    helpers=[];limits=[]
    for name,prefix,ty,count,get,cap,_ in TABLES:
        fields.append(name+':usize');values.append(name+':r::'+count+'(p)')
        if compact:continue
        limits.append('r::'+count+'(&p)>'+str(cap))
        helpers.append('fn q_'+prefix+'(p:&r::Contracts,i:usize)->'+ty+'{if i<r::'+count+'(p){return r::'+get+'(p,i);}return '+zeros[name]+';}')
        for i in range(cap):
            fields.append(prefix+str(i)+':'+ty);values.append(prefix+str(i)+':q_'+prefix+'(p,'+str(i)+')')
    if compact:
        for name,prefix,ty,count,get in [('first','l','r::Leaf','leaf_count','leaf'),('last','l','r::Leaf','leaf_count','leaf'),
                                        ('path_first','p','usize','path_count','path_step'),('path_last','p','usize','path_count','path_step'),
                                        ('consume_first','c','r::Capability','consumed_count','consumed'),('consume_last','c','r::Capability','consumed_count','consumed')]:
            table={'l':'leaves','p':'paths','c':'consumed'}[prefix]
            helpers.append('fn q_'+name+'(p:&r::Contracts)->'+ty+'{let n=r::'+count+'(p);if n==0{return '+zeros[table]+';}return r::'+get+'(p,'+('n-1' if name in ('last','path_last','consume_last') else '0')+');}')
            fields.append(name+':'+ty);values.append(name+':q_'+name+'(p)')
    return ('import compiler::resource_contracts as r;import compiler::source as text;import compiler::parser as parser;'
        +'type Data = {'+','.join(fields)+'};type Output = {data:Option<Data>,error:Option<r::Diagnostic>};'
        +''.join(helpers)+'fn collect(p:&r::Contracts)->Data{return Data{'+','.join(values)+'};}'
        +'fn failure(code:u8)->Output{return Output{data:None,error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}'
        +'fn main()->Output{let mut b=vec_new::<u8>();let status=io_read_input(&mut b);if status!=0{return failure(status);}match text::from_bytes(b){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s,'+str(bits)+')'
        +'{Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{'
        +('if '+'||'.join(limits)+'{return failure(253);}' if limits else '')
        +'return Output{data:Some(collect(&p)),error:None};},}},};}')


def expand(raw):
    data={k:raw[k] for k in META};keys=set(META)
    require(all(type(v) is int and v>=0 for v in data.values()) and data['types']>=7,'invalid contract metadata')
    for name,prefix,_,_,_,cap,zero in TABLES:
        n=raw[name];keys.add(name);require(type(n) is int and 0<=n<=cap,'contract observer capacity exceeded')
        rows=[]
        for i in range(cap):
            key=prefix+str(i);keys.add(key)
            if i<n:rows.append(raw[key])
            else:require(protocol.exact(raw[key],zero),'nonzero unused contract row')
        data[name]=rows
    require(set(raw)==keys,'wrong contract observation keys');return data


def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema']==1 and data.get('component')=='resource-contracts'
            and data.get('scope')=='signature-contracts-and-body-types','invalid contract fixture manifest')
    rows=data['cases']
    require([c['id'] for c in rows]==[f'C{i}' for i in range(829,869)] and len({c['name'] for c in rows})==40
            and sum('data' in c['expected'] for c in rows)==20,'missing fixed contract cases')
    return rows


def check(case,output,compact=False):
    raw=protocol.decode(output);expected=case['expected']
    if 'error' in expected:
        e=expected['error'];value=dict(data=NONE,error={'Some':dict(phase=e['phase'],code=e['code'],position=position(case['source'].encode(),e['byte_offset']))})
        protocol.require_equal(case,raw,protocol.returned(value),'contract_diagnostic_mismatch');return None
    value=raw['value']
    require(protocol.exact({**raw,'value':None},protocol.returned(None)) and set(value)=={'data','error'}
            and protocol.exact(value['error'],NONE) and set(value['data'])=={'Some'},'wrong contract observation protocol')
    data=value['data']['Some'] if compact else expand(value['data']['Some'])
    protocol.require_equal(case,data,expected['data'],'contract_table_mismatch');return data


def negative_controls(case,data):
    count=0
    for path,old in storage.scalar_paths(data):
        require(type(old) in (int,bool),'unexpected contract scalar')
        bad=copy.deepcopy(data);target=bad
        for key in path[:-1]:target=target[key]
        target[path[-1]]=not old if type(old) is bool else old+1
        try:protocol.require_equal(case,bad,case['expected']['data'],'negative_contract_control')
        except ValueError:count+=1
        else:raise ValueError('corrupt contract leaf accepted: '+repr(path))
    return count


def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',signature_contracts_verified=False,ordinary_body_types_verified=False,
                  body_ownership_verified=False,capability_flow_verified=False,cleanup_verified=False,complete_acceptance=False,
                  cases=[],probes=[],scalar_mutations=0,protocol_controls=[],owner_controls=[])
    root=recorder.directory/'resource-contracts';root.mkdir();standalone=root/'standalone';standalone.mkdir();programs={}
    for key,bits,compact in [('64',64,False),('wide',64,True),('32',32,True)]:
        folder=root/('query'+key);folder.mkdir();(folder/'main.cappu').write_bytes(driver(bits,compact).encode())
        manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8')
        target=folder/('query.exe' if os.name=='nt' else 'query');recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD])
        copied=standalone/(f'query{key}.exe' if os.name=='nt' else f'query{key}');shutil.copy2(target,copied);programs[key]=(manifest,copied)
        result['query'+key]=dict(c_sha256=digest(target.with_suffix('.c')),binary_sha256=digest(copied))
    data=protocol.decode(FIXTURES.read_text(encoding='utf8'));probes=data['probes']
    require([p['id'] for p in probes]==['leaves-256','leaves-257','path-128','path-129','copy-dag-100','unsupported-target','wrong-body-identity'],'missing contract bound controls')
    prepared=[]
    for case in [*fixtures(),*probes]:
        compact=case in probes;key='32' if case['bits']==32 else ('wide' if compact else '64')
        folder=root/case['id'];folder.mkdir();source=folder/'input.cappu';source.write_bytes(case['source'].encode())
        prepared.append((case,compact,key,source))
    vm_outputs={}
    for key,(manifest,_) in programs.items():
        group=[entry for entry in prepared if entry[2]==key]
        outputs=vm_queries(recorder,compiler,manifest,standalone,
                            [['--input',source,'--fuel','50000000'] for _,_,_,source in group])
        for (case,_,_,_),raw in zip(group,outputs):vm_outputs[case['id']]=raw
    for case,compact,key,source in prepared:
        manifest,copied=programs[key];outputs=[]
        for mode in ('vm','native'):
            cmd=[compiler,'run',manifest] if mode=='vm' else [copied]
            out=vm_outputs[case['id']] if mode=='vm' else recorder.run([*cmd,'--input',source,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''})
            observed=check(case,out,compact);outputs.append(protocol.decode(out))
            if mode=='native' and not compact and observed is not None:
                result['scalar_mutations']+=negative_controls(case,observed)
                bad=protocol.decode(out);bad['value']['error']['None']=1
                try:check(case,json.dumps(bad))
                except ValueError:result['protocol_controls'].append(case['id']+'-integer-none')
                else:raise ValueError('integer None tag passed contract protocol')
        require(protocol.exact(outputs[0],outputs[1]),'VM/native ownership contracts differ')
        result['probes' if compact else 'cases'].append(dict(id=case['id'],status='passed',source_sha256=digest(source)))
    for name,imports,source,code in [
        ('scalar-backend','import compiler::c11 as c;','fn bad(p:r::Contracts){let _=c::emit(&p);}','E2001'),
        ('aggregate-backend','import compiler::c11_aggregate as c;','fn bad(p:r::Contracts){let _=c::emit(&p);}','E2001'),
        ('prepared-is-not-contracts','import compiler::resource_storage as s;','fn bad(p:s::Prepared)->r::Contracts{return p;}','E2001'),
        ('private-data','','fn bad(p:&r::Contracts){let _=p.data;}','E1012'),
        ('private-prepared','','fn bad(p:&r::Contracts){let _=p.prepared;}','E1012'),
    ]:
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text('import compiler::resource_contracts as r;'+imports+source+'fn main(){}',encoding='utf8')
        manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8')
        target=folder/('forbidden.exe' if os.name=='nt' else 'forbidden')
        for cmd in ([compiler,'check',manifest],[compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]):
            out=recorder.run(cmd,expected=1);require(code in out,'wrong ownership contract owner rejection')
            require(not target.exists() and not target.with_suffix('.c').exists(),'unchecked contract owner emitted output')
        result['owner_controls'].append(name)
    result.update(status='passed',signature_contracts_verified=True,ordinary_body_types_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',required=True,type=Path);p.add_argument('--cc');p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','Stage 0 missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler),contract_manifest_sha256=digest(FIXTURES),resource_contracts={})
        accept(ctx.recorder,compiler,ctx.cc,ctx.report['resource_contracts'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        directory=(args.output or ROOT/'build/resource-contracts'/uuid.uuid4().hex).resolve()
        r=verify.run_gates(directory,args.timeout,gates=(verify.Gate('resource-contracts',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print(f"Resource contracts {r['status']} (signature + ordinary types only): {directory/'report.json'}")
    return {'passed':0,'failed':1,'incomplete':2}[r['status']]


if __name__=='__main__':raise SystemExit(main())

"""Verify checked resource origins/capabilities with explicit single-file host bindings."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST,digest,position, QUERY_BUILD

FIXTURES=ROOT/'compiler/fixtures/resource-cleanup/checked-flow.json'
OVERLAP=ROOT/'compiler/fixtures/resource-cleanup/flow.json'
NONE={'None':True};EMPTY=dict(found=False,a=0,b=0,c=0,d=0,flag=False)
GRANTS=64;QUERIES=8;HEADER=394

def require(test,message):
    if not test:raise ValueError(message)

def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema']==1 and data.get('component')=='resource-checked-flow'
            and data.get('scope')=='single-file-explicit-host-bindings','wrong checked flow scope')
    rows=data['cases'];require([c['id'] for c in rows]==[f'C{i}' for i in range(1200,1240)] and len({c['name'] for c in rows})==40,'missing checked flow cases')
    for c in rows:
        require(type(c['bits']) is int and c['bits']==64 and len(c['grants'])<=GRANTS and len(c['queries'])<=QUERIES,'observer capacity exceeded')
        for g in c['grants']:require(set(g)=={'function','operation'} and all(type(x) is int and x>=0 for x in g.values()),'invalid binding observation metadata')
        for q in c['queries']:require(set(q)=={'kind','index','aux'} and all(type(x) is int and x>=0 for x in q.values()) and 1<=q['kind']<=8,'invalid semantic query')
        if 'queries' in c['expected']:require(len(c['queries'])==len(c['expected']['queries']),'incomplete consumer oracle')
    return rows

def encode(case):
    b=bytearray([len(case['grants'])])
    for g in case['grants']:b+=struct.pack('<IB',g['function'],g['operation'])
    b+=bytes(321-len(b));b.append(len(case['queries']))
    for q in case['queries']:b+=struct.pack('<BII',q['kind'],q['index'],q['aux'])
    b+=bytes(HEADER-len(b));return bytes(b)+case['source'].encode()

def driver():
    fields=','.join(f'q{i}:Snapshot' for i in range(QUERIES));empty=','.join(f'q{i}:empty()' for i in range(QUERIES));values=','.join(f'q{i}:observe(&p,&raw,{i})' for i in range(QUERIES))
    return '''import compiler::resource_flow as r;import compiler::source as text;
type Snapshot = {found:bool,a:usize,b:usize,c:usize,d:usize,flag:bool};
type Output = {error:Option<r::Diagnostic>,'''+fields+'''};
fn empty()->Snapshot{return Snapshot{found:false,a:0,b:0,c:0,d:0,flag:false};}
fn row(a:usize,b:usize,c:usize,d:usize,flag:bool)->Snapshot{return Snapshot{found:true,a:a,b:b,c:c,d:d,flag:flag};}
fn u32_at(raw:&Vec<u8>,at:usize)->usize{return (vec_get_copy(raw,at) as usize)+(vec_get_copy(raw,at+1) as usize)*256+(vec_get_copy(raw,at+2) as usize)*65536+(vec_get_copy(raw,at+3) as usize)*16777216;}
fn observe(p:&r::Checked,raw:&Vec<u8>,q:usize)->Snapshot{
 if q>=(vec_get_copy(raw,321) as usize){return empty();}let at=322+q*9;let kind=vec_get_copy(raw,at);let i=u32_at(raw,at+1);let aux=u32_at(raw,at+5);
 if kind==1 && i<r::primitive_count(p){let x=r::primitive(p,i);return row(x.function,x.operation as usize,x.at,0,false);}
 if kind==2 && i<r::origin_count(p){let x=r::origin(p,i);let mut node=0usize;let mut has=false;match x.node{Some(n)=>{node=n;has=true;},None=>{},};return row(x.kind as usize,x.function,node,x.leaf,has);}
 if kind==3 && i<r::call_count(p){let x=r::call(p,i);let mut primitive=0usize;match x.primitive{Some(n)=>{primitive=n+1;},None=>{},};return row(x.node,x.callee,primitive,0,x.reachable);}
 if kind==4 && i<r::exit_count(p){let x=r::exit_info(p,i);let mut s=0usize;let mut has=false;match x.statement{Some(n)=>{s=n;has=true;},None=>{},};return row(x.function,s,x.at,0,has);}
 if kind==5 && i<r::slot_count(p){let x=r::slot(p,i);let mut first=0usize;if x.path.count!=0{first=r::path_at(p,x.path.start);}return row(x.root,x.type_id,x.path.count,first,false);}
 if kind==6 && i<r::root_count(p){let x=r::root_info(p,i);return row(x.kind as usize,x.index,x.slots.count,x.type_id,false);}
 if kind==7{return row(r::root_count(p),r::slot_count(p),r::origin_count(p),r::primitive_count(p),false);}
 if kind==8 && i<r::boundary_count(p){let x=r::boundary(p,i);if aux<x.states.count{return row(r::state_at(p,x.states.start+aux) as usize,0,0,0,x.reachable);}}
 return empty();
}
fn failure(code:u8)->Output{return Output{error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}}),'''+empty+'''};}
fn main()->Output{let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(status);}
 if vec_len(&raw)<394 || vec_get_copy(&raw,0)>64 || vec_get_copy(&raw,321)>8{return failure(253);}
 let mut grants=vec_new::<r::Grant>();let mut i=0usize;while i<(vec_get_copy(&raw,0) as usize){let g=r::Grant{function:u32_at(&raw,1+i*5),operation:vec_get_copy(&raw,5+i*5)};match vec_try_push(&mut grants,g){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 let mut source=vec_new::<u8>();i=394;while i<vec_len(&raw){let b=vec_get_copy(&raw,i);match vec_try_push(&mut source,b){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 match text::from_bytes(source){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s,64,&grants){Err(e)=>{return Output{error:Some(e),'''+empty+'''};},Ok(p)=>{return Output{error:None,'''+values+'''};},}}};
}'''

def expected_value(case):
    value={f'q{i}':copy.deepcopy(EMPTY) for i in range(QUERIES)};e=case['expected']
    if 'error' in e:
        x=e['error'];value['error']={'Some':dict(phase=x['phase'],code=x['code'],position=position(case['source'].encode(),x['byte_offset']))}
    else:
        value['error']=copy.deepcopy(NONE)
        for i,q in enumerate(e['queries']):value[f'q{i}']=copy.deepcopy(q)
    return value

def check(case,output):
    actual=protocol.decode(output);protocol.require_equal(case,actual,protocol.returned(expected_value(case)),'checked_flow_mismatch');return actual['value']

def negative_controls(case,value):
    from compiler.verify_resource_storage import scalar_paths
    count=0
    for path,old in scalar_paths(value):
        bad=copy.deepcopy(value);cursor=bad
        for key in path[:-1]:cursor=cursor[key]
        cursor[path[-1]]=not old if type(old) is bool else old+1
        try:check(case,json.dumps(protocol.returned(bad)))
        except ValueError:count+=1
        else:raise ValueError('checked flow metadata mutation accepted: '+repr(path))
    return count

def overlap_cases():
    original=protocol.decode(OVERLAP.read_text(encoding='utf8'))['cases']
    require([c['id'] for c in original]==[f'C{i}' for i in range(708,724)],'missing frozen flow overlap')
    rows=[]
    for case in original:
        cid=case['id'];source=case['source']
        grants=[dict(function=i,operation=1 if i<2 else 2) for i in range(6)]
        if cid=='C722':grants=[dict(function=0,operation=1),dict(function=1,operation=2),dict(function=2,operation=2)]
        expected=dict(queries=[]);status='semantic-overlap'
        # These are source-derived first diagnostics, not a permissive "any
        # rejection" comparator. Upstream ordinary type errors retain phase 5.
        errors={
            'C711':(9,2,source.rfind('strip(issue());')),
            'C712':(5,4,source.rfind('return t;')),
            'C713':(9,1,source.rfind('strip(t)')+6),
            'C714':(9,3,source.rfind('clear(t)')),
            'C717':(9,4,source.rfind('return After')),
            'C719':(9,6,source.rfind('if flag')),
            'C720':(9,6,source.rfind('while i<n')),
            'C723':(5,4,source.rfind('return issue_b();')),
        }
        if cid in errors:
            phase,code,at=errors[cid];require(at>=0,'missing overlap diagnostic source anchor')
            expected=dict(error=dict(phase=phase,code=code,byte_offset=at))
        elif cid=='C721':
            # The old fixture uses decimal suffixes outside this F0 parser.
            # Preserve that exact boundary; do not count it as semantic success.
            expected=dict(error=dict(phase=0,code=3,byte_offset=source.index('0usize')+1));status='upstream-parser-boundary'
        rows.append(dict(id=cid,source=source,grants=grants,queries=[],expected=expected,coverage=status))
    original=next(c for c in rows if c['id']=='C721')
    require(original['source'].count('let mut i=0usize;')==1,'normalization control changed')
    rows.append(dict(id='C721-explicit-annotation-control',source=original['source'].replace('let mut i=0usize;','let mut i:usize=0;'),
                     grants=original['grants'],queries=[],expected=dict(queries=[]),coverage='explicit-type-annotation-control'))
    return rows

def _accept_flow(recorder,compiler,cc,result):
    result.update(status='incomplete',body_ownership_verified=False,capability_flow_verified=False,
                  initialization_and_moves_verified=False,single_file_host_bindings_verified=False,
                  module_authority_verified=False,cleanup_verified=False,user_codegen_verified=False,complete_acceptance=False,
                  cases=[],probes=[],overlap=[],mutations=0,protocol_controls=[],owner_controls=[])
    root=recorder.directory/'resource-flow';root.mkdir();standalone=root/'standalone';standalone.mkdir();folder=root/'query';folder.mkdir()
    (folder/'main.cappu').write_bytes(driver().encode());manifest=folder/'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8')
    target=folder/('query.exe' if os.name=='nt' else 'query');recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD])
    copied=standalone/target.name;shutil.copy2(target,copied);result['query']=dict(c_sha256=digest(target.with_suffix('.c')),binary_sha256=digest(copied))
    probes=protocol.decode(FIXTURES.read_text(encoding='utf8'))['probes']
    require([p['id'] for p in probes]==['origin-matrix-capacity','fresh-loop-carried-value','rigid-loop-carried-original',
            'fresh-branch-replacement','two-input-passthrough-arguments','conditional-fresh-leftover'],'missing origin matrix / loop / generative probes')
    for case in [*fixtures(),*probes]:
        folder=root/case['id'];folder.mkdir();path=folder/'input.bin';path.write_bytes(encode(case));outputs=[]
        for mode in ('vm','native'):
            cmd=[compiler,'run',manifest] if mode=='vm' else [copied]
            out=recorder.run([*cmd,'--input',path,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''} if mode=='native' else None)
            value=check(case,out);outputs.append(protocol.decode(out))
            if mode=='native':
                result['mutations']+=negative_controls(case,value)
                bad=protocol.decode(out);bad['choices_used']=False
                try:check(case,json.dumps(bad))
                except ValueError:result['protocol_controls'].append(case['id']+'-boolean-choice-count')
                else:raise ValueError('boolean runtime choice count accepted by checked flow protocol')
        require(protocol.exact(outputs[0],outputs[1]),'VM/native checked flow differs')
        result['probes' if case in probes else 'cases'].append(dict(id=case['id'],status='passed',input_sha256=digest(path)))
    for case in overlap_cases():
        folder=root/('overlap-'+case['id']);folder.mkdir();path=folder/'input.bin';path.write_bytes(encode(case));outputs=[]
        for mode in ('vm','native'):
            cmd=[compiler,'run',manifest] if mode=='vm' else [copied]
            out=recorder.run([*cmd,'--input',path,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''} if mode=='native' else None)
            check(case,out);outputs.append(protocol.decode(out))
        require(protocol.exact(outputs[0],outputs[1]),'VM/native overlap differs')
        result['overlap'].append(dict(id=case['id'],status='boundary-verified' if case['coverage']=='upstream-parser-boundary' else 'passed',coverage=case['coverage'],input_sha256=digest(path)))
    for name,imports,body,code in [
        ('scalar-backend','import compiler::c11 as c;','fn bad(p:r::Checked){let _=c::emit(&p);}','E2001'),
        ('aggregate-backend','import compiler::c11_aggregate as c;','fn bad(p:r::Checked){let _=c::emit(&p);}','E2001'),
        ('moves-not-checked','import compiler::resource_moves as m;','fn bad(p:m::Moves)->r::Checked{return p;}','E2001'),
        ('private-data','','fn bad(p:&r::Checked){let _=p.data;}','E1012'),
        ('private-moved','','fn bad(p:&r::Checked){let _=p.moved;}','E1012'),
    ]:
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text('import compiler::resource_flow as r;'+imports+body+'fn main(){}',encoding='utf8')
        m=folder/'cappu.toml';m.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8');target=folder/'forbidden.exe'
        for cmd in ([compiler,'check',m],[compiler,'build',m,'-o',target,'--cc',cc, *QUERY_BUILD]):
            out=recorder.run(cmd,expected=1);require('error['+code+']' in out and not target.exists() and not target.with_suffix('.c').exists(),'checked owner boundary failed')
        result['owner_controls'].append(name)


# Sub-suites of the normal flow gate: (task name, module, result key). The
# gate also exercises a separately compiled public consumer; it does not
# promote the frontend owner to executable cleanup IR. Each part uses its own
# directory and result, so they run concurrently when the recorder supports it.
SUB_SUITES = (
    ('handoff', 'verify_resource_handoff', 'handoff'),
    ('evaluation-plan', 'verify_evaluation_plan', 'evaluation_plan'),
    ('variant-flow', 'verify_variant_flow', 'variant_flow'),
    ('variant-outputs', 'verify_variant_outputs', 'variant_outputs'),
    ('tagged-constructors', 'verify_tagged_constructors', 'tagged_constructors'),
    ('tagged-refinements', 'verify_tagged_refinements', 'tagged_refinements'),
    ('tagged-capabilities', 'verify_tagged_capabilities', 'tagged_capabilities'),
    ('variant-routes', 'verify_variant_routes', 'variant_original_routes'),
    ('variant-inputs', 'verify_variant_inputs', 'variant_conditional_inputs'),
    ('variant-plan', 'verify_variant_plan', 'variant_plan'),
    ('named-match-capabilities', 'verify_named_match_capabilities', 'named_match_capabilities'),
    ('match-result-capabilities', 'verify_match_result_capabilities', 'match_result_capabilities'),
    ('inflight-reference', 'verify_inflight_values', 'inflight_reference'),
    ('reference-values', 'verify_reference_values', 'reference_values'),
    ('reference-execution', 'verify_reference_execution', 'reference_execution'),
    ('reference-native', 'verify_reference_native', 'reference_native'),
    ('generic-native', 'verify_generic_native', 'generic_native'),
    ('instance-flow', 'verify_instance_flow', 'instance_flow'),
    ('instance-native', 'verify_instance_native', 'instance_native'),
    ('local-references', 'verify_local_references', 'local_references'),
    ('reference-returns', 'verify_reference_returns', 'reference_returns'),
    ('reference-leaves', 'verify_reference_leaves', 'reference_leaves'),
    ('inflight-storage', 'verify_inflight_storage', 'inflight_storage'),
    ('inflight-state', 'verify_inflight_state', 'inflight_state'),
    ('inflight-checked', 'verify_inflight_checked', 'inflight_checked'),
    ('conditional-fresh-output', 'verify_conditional_fresh_output', 'conditional_fresh_output'),
)


def accept(recorder,compiler,cc,result):
    import importlib
    tasks = [('flow', lambda r: _accept_flow(r,compiler,cc,result))]
    for name, module_name, key in SUB_SUITES:
        module = importlib.import_module('compiler.' + module_name)
        result[key] = {}
        tasks.append((name, lambda r, accept=module.accept, observed=result[key]: accept(r,compiler,cc,observed)))
    parallel = getattr(recorder, 'parallel', None)
    if parallel is not None:
        parallel(tasks)
    else:
        for _, task in tasks:
            task(recorder)
    result.update(status='passed',body_ownership_verified=True,capability_flow_verified=True,initialization_and_moves_verified=True,single_file_host_bindings_verified=True)

def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',required=True,type=Path);p.add_argument('--cc');p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure('tool_missing','stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),flow_manifest_sha256=digest(FIXTURES),flow_overlap_sha256=digest(OVERLAP),resource_flow={});accept(ctx.recorder,tool,ctx.cc,ctx.report['resource_flow'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        directory=(args.output or ROOT/'build/resource-flow'/uuid.uuid4().hex).resolve();report=verify.run_gates(directory,args.timeout,gates=(verify.Gate('resource-flow',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print(f"Resource flow {report['status']} (single-file checked frontend): {directory/'report.json'}")
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]

if __name__=='__main__':raise SystemExit(main())

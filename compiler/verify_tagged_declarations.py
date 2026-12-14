"""Observe checked finite declarations; constructors and member refinements stay separate."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT)not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_parser as union
from compiler import verify_resource_storage as storage
from compiler.verify_lexer import COMPILER_MANIFEST,digest,position, QUERY_BUILD
from compiler.verify_query_batch import vm_queries

FIXTURES=ROOT/'compiler/fixtures/variants/tagged-declarations.json'
EMPTY_TAG=dict(declaration=0,tag=0,payload=0,union_declaration=0,cases=dict(start=0,count=0),public_match=False,at=0)
EMPTY_CASE=dict(item=dict(value=0,negative=False,member=0,name={'None':True},at=0),type_kind=0,type_index=0,capabilities=0,first_capability=0,last_capability=0)
TAGS=8;CASES=80

def require(test,message):
    if not test:raise ValueError(message)

def fixtures():
    m=protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(m.get('schema'))is int and m['schema']==1 and m.get('component')=='tagged-variant-declarations'
        and m.get('range')=='C2000-C2099','wrong declaration fixture scope')
    rows=m['cases'];require([c['id']for c in rows]==[f'C{i}'for i in range(2000,2050)]and len({c['name']for c in rows})==50,'incomplete finite declaration matrix')
    require([c['id']for c in m['probes']]==['seventy-members'],'missing wide declaration probe')
    for c in rows+m['probes']:
        require(set(c['guards'])=={'ordinary','signature','checked'},'missing semantic boundary oracle')
        require(type(c['seed_exit'])is int and c['seed_exit']in(0,1,2),'invalid reference exit')
        for boundary in c['guards'].values():
            require(set(boundary)=={'phase','code','at'}and all(type(v)is int and v>=0 for v in boundary.values()),'invalid declaration phase observation')
        if 'data'in c['expected']:
            data=c['expected']['data'];require(len(data['tagged'])<=TAGS and len(data['cases'])<=CASES,'declaration observer capacity exceeded')
    return rows,m['probes']

def driver():
    empty='parser::Range{start:0,count:0}'
    tag='r::Tagged{declaration:0,tag:0,payload:0,union_declaration:0,cases:'+empty+',public_match:false,at:0}'
    case='Case{item:r::TagCase{value:0,negative:false,member:0,name:None,at:0},type_kind:0,type_index:0,capabilities:0,first_capability:0,last_capability:0}'
    fields='tagged:usize,cases:usize,'+','.join([f't{i}:r::Tagged'for i in range(TAGS)]+[f'c{i}:Case'for i in range(CASES)])
    values='tagged:r::tagged_count(p),cases:r::tag_case_count(p),'+','.join([f't{i}:q_t(p,{i})'for i in range(TAGS)]+[f'c{i}:q_c(p,{i})'for i in range(CASES)])
    return '''import compiler::resource_types as r;import compiler::parser as parser;import compiler::source as text;
type Case = {item:r::TagCase,type_kind:u8,type_index:usize,capabilities:usize,first_capability:usize,last_capability:usize};
type Data = {'''+fields+'''};type Output = {data:Option<Data>,error:Option<r::Diagnostic>};
fn q_t(p:&r::Signatures,i:usize)->r::Tagged{if i<r::tagged_count(p){return r::tagged(p,i);}return '''+tag+''';}
fn q_c(p:&r::Signatures,i:usize)->Case{if i>=r::tag_case_count(p){return '''+case+''';}
 let item=r::tag_case(p,i);let ty=r::type_use(p,r::field_type_use(p,item.member));let mut first=0usize;let mut last=0usize;
 if ty.capabilities.count!=0{first=r::capability(p,ty.capabilities.start).concept_id+1;last=r::capability(p,ty.capabilities.start+ty.capabilities.count-1).concept_id+1;}
 return Case{item:item,type_kind:ty.kind,type_index:ty.index,capabilities:ty.capabilities.count,first_capability:first,last_capability:last};}
fn collect(p:&r::Signatures)->Data{return Data{'''+values+'''};}
fn failure(code:u8)->Output{return Output{data:None,error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}
fn main()->Output{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}
 match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s){Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{
 if r::tagged_count(&p)>8 || r::tag_case_count(&p)>80{return failure(253);}return Output{data:Some(collect(&p)),error:None};},};},};}
'''

def expected(case):
    e=case['expected']
    if 'error'in e:
        x=e['error'];return dict(data={'None':True},error={'Some':dict(phase=x['phase'],code=x['code'],position=position(case['source'].encode(),x['byte_offset']))})
    d=e['data'];rows=dict(tagged=len(d['tagged']),cases=len(d['cases']))
    for i in range(TAGS):rows[f't{i}']=copy.deepcopy(d['tagged'][i]if i<len(d['tagged'])else EMPTY_TAG)
    for i in range(CASES):rows[f'c{i}']=copy.deepcopy(d['cases'][i]if i<len(d['cases'])else EMPTY_CASE)
    return dict(data={'Some':rows},error={'None':True})

def check(case,raw):
    value=protocol.decode(raw);protocol.require_equal(case,value,protocol.returned(expected(case)),'tagged_declaration_mismatch');return value['value']

def negative_controls(case,value):
    selected=copy.deepcopy(value)
    if 'Some'in selected['data']:
        d=selected['data']['Some'];keys={'tagged','cases'}
        keys.update(f't{i}'for i in range(min(TAGS,d['tagged']+1)));keys.update(f'c{i}'for i in range(min(CASES,d['cases']+1)))
        selected['data']['Some']={k:v for k,v in d.items()if k in keys}
    count=0
    for path,old in storage.scalar_paths(selected):
        bad=copy.deepcopy(value);cursor=bad
        for k in path[:-1]:cursor=cursor[k]
        cursor[path[-1]]=not old if type(old)is bool else old+1
        try:check(case,json.dumps(protocol.returned(bad)))
        except ValueError:count+=1
        else:raise ValueError('declaration metadata mutation accepted: '+repr(path))
    return count

def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',finite_tag_declarations_verified=False,constructors_verified=False,member_refinements_verified=False,
        public_match_semantics_verified=False,cleanup_verified=False,user_codegen_verified=False,cases=[],probes=[],semantic_guards=[],owner_controls=[],mutations=0,protocol_controls=[],reference_decisions=[])
    result['manifest_sha256']=digest(FIXTURES)
    root=recorder.directory/'tagged-declarations';root.mkdir();isolated=root/'standalone';isolated.mkdir()
    def project(name,source):
        folder= root / (name + "-source");folder.mkdir();(folder/'main.cappu').write_text(source,encoding='utf8',newline='\n');manifest=folder/'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8');return manifest
    def build(name,manifest):
        target=root/(name+('.exe'if os.name=='nt'else''));recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]);copied=isolated/target.name;shutil.copy2(target,copied)
        result.setdefault('emitters',[]).append(dict(name=name,c_sha256=digest(target.with_suffix('.c')),binary_sha256=digest(copied)));return copied
    manifest=project('consumer',driver());native=build('consumer',manifest);cases,probes=fixtures()
    prepared=[]
    for case in cases+probes:
        folder=root/case['id'];folder.mkdir();source=folder/'source.cappu';source.write_bytes(case['source'].encode())
        prepared.append((case,folder,source))
    queries=[['--input',source,'--fuel','100000000'] for _,_,source in prepared]
    vm_outputs=vm_queries(recorder,compiler,manifest,isolated,queries)
    for (case,folder,source),vm_raw in zip(prepared,vm_outputs):
        outputs=[]
        for mode in('vm','native'):
            command=[compiler,'run',manifest]if mode=='vm'else[native]
            out=vm_raw if mode=='vm'else recorder.run([*command,'--input',source,'--fuel','100000000'],cwd=isolated,env={**os.environ,'PATH':''})
            value=check(case,out);outputs.append(protocol.decode(out));(folder/(mode+'.json')).write_text(out,encoding='utf8',newline='\n')
            if mode=='native':
                result['mutations']+=negative_controls(case,value)
                for replacement in(False,0.0):
                    bad=protocol.decode(out);bad['choices_used']=replacement
                    try:check(case,json.dumps(bad))
                    except ValueError:result['protocol_controls'].append(case['id']+'-'+repr(replacement))
                    else:raise ValueError('invalid result protocol accepted')
        require(protocol.exact(outputs[0],outputs[1]),'VM/native finite declaration tables differ')
        recorder.run([compiler,'check',source],expected=case['seed_exit'],kind='reference_decision_mismatch')
        result['probes'if case in probes else'cases'].append(dict(id=case['id'],status='passed',source_sha256=digest(source),output_sha256=digest(folder/'native.json')))
        result['reference_decisions'].append(dict(id=case['id'],exit=case['seed_exit'],scope=case['scope']))
    guard_manifest=project('guard',union.guard_driver());guard=build('guard',guard_manifest)
    guard_outputs=vm_queries(recorder,compiler,guard_manifest,isolated,queries)
    for (case,_,source),vm_raw in zip(prepared,guard_outputs):
        for mode in('vm','native'):
            command=[compiler,'run',guard_manifest]if mode=='vm'else[guard]
            out=vm_raw if mode=='vm'else recorder.run([*command,'--input',source,'--fuel','100000000'],cwd=isolated,env={**os.environ,'PATH':''})
            require(protocol.exact(protocol.decode(out),protocol.returned(case['guards'])),'finite declaration and body owner boundary differ')
        result['semantic_guards'].append(dict(id=case['id'],status='passed'))
    for name,body,code in(
        ('record-not-signatures','fn bad(v:r::Tagged)->r::Signatures{return v;}','E2001'),
        ('private-tables','fn bad(p:&r::Signatures){let _=p.data.tagged;}','E1012'),
        ('signature-not-bound','fn bad(p:r::Signatures)->b::Bound{return p;}','E2001')):
        control=project(name,'import compiler::resource_types as r;import compiler::resource_bind as b;'+body+'fn main(){}');target=control.parent/'forbidden.exe'
        for command in([compiler,'check',control],[compiler,'build',control,'-o',target,'--cc',cc, *QUERY_BUILD]):
            out=recorder.run(command,expected=1);require('error['+code+']'in out and not target.exists()and not target.with_suffix('.c').exists(),'unvalidated owner control failed')
        result['owner_controls'].append(name)
    result.update(status='passed',finite_tag_declarations_verified=True)

def main(argv=None):
    import verify
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--cappu',type=Path,required=True);parser.add_argument('--cc');parser.add_argument('--output',type=Path);parser.add_argument('--timeout',type=float,default=600);args=parser.parse_args(argv)
    if args.timeout<=0:parser.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler),tagged_declarations_manifest_sha256=digest(FIXTURES),tagged_declarations={});accept(ctx.recorder,compiler,ctx.cc,ctx.report['tagged_declarations'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        folder=(args.output or ROOT/'build/tagged-declarations'/uuid.uuid4().hex).resolve();report=verify.run_gates(folder,args.timeout,gates=(verify.Gate('tagged-declarations',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Finite declarations',report['status'],'(not constructor or matching semantics)');return {'passed':0,'failed':1,'incomplete':2}[report['status']]

if __name__=='__main__':raise SystemExit(main())

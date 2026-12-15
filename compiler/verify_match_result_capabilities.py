"""Check result origins, remaining capabilities and reachable flow, not execution."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import verify_resource_flow as flow
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD

FIXTURES=ROOT/'compiler/fixtures/variants/match-result-capabilities.json'
KEYS=('phase','code','at','rigid','fresh','slots','caps','reachable','dead','exits',
      'input_code','input_at','plan_phase','plan_code','plan_at')


def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf8'))
    flow.require(data['schema']==1 and data['component']=='match-result-capabilities'
                 and data['scope']=='checked-origin-capability-flow-not-user-execution','wrong result flow scope')
    rows=data['cases']
    flow.require([c['id'] for c in rows]==[f'C{i}' for i in range(4300,4320)],'missing result flow cases')
    for case in rows:
        flow.require(hashlib.sha256(case['source'].encode()).hexdigest()==case['source_sha256'],'result flow source changed')
        flow.require(case['grants']==[[0,1],[1,2],[2,2],[3,2]],'result flow uses the four explicit fixed host bindings')
        flow.require(set(case['expected'])==set(KEYS) and all(type(x) is int and x>=0 for x in case['expected'].values()),'invalid result flow oracle')
        flow.require(case['source'].count('fn '+case['focus']+'(')==1,'ambiguous focus function')
    return rows


def encode(case):
    at=case['source'].index('fn '+case['focus']+'(')+3
    return at.to_bytes(4,'little')+case['source'].encode()


def driver(factory='explicit'):
    flow.require(factory in {'explicit','source'},'unknown result flow factory')
    if factory=='source':
        factory_body='return r::analyze(s,64,grants);'
    else:
        factory_body=r'''match model::analyze_results(s){Err(e)=>{return result::err::<r::Checked,r::Diagnostic>(r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},Ok(m)=>{
match contracts::resolve(m,64){Err(e)=>{return result::err::<r::Checked,r::Diagnostic>(r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},Ok(c)=>{return r::check(c,grants);}};}};'''
    return (r'''import compiler::resource_model as model;import compiler::resource_contracts as contracts;
import compiler::resource_flow as r;import compiler::source as text;
import std::result as result;
import compiler::evaluation_input as evaluation;import compiler::resource_plan as plan;
type Out = {phase:u8,code:u8,at:usize,rigid:usize,fresh:usize,slots:usize,caps:usize,reachable:usize,dead:usize,exits:usize,
input_code:u8,input_at:usize,plan_phase:u8,plan_code:u8,plan_at:usize};
fn out(phase:u8,code:u8,at:usize)->Out{return Out{phase:phase,code:code,at:at,rigid:0,fresh:0,slots:0,caps:0,reachable:0,dead:0,exits:0,
input_code:0,input_at:0,plan_phase:0,plan_code:0,plan_at:0};}
fn checked(s:text::Source,grants:&Vec<r::Grant>)->result::Result<r::Checked,r::Diagnostic>{FACTORY}
fn main()->Out{let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0||vec_len(&raw)<4{return out(255,255,0);}
let focus=(vec_get_copy(&raw,0) as usize)+(vec_get_copy(&raw,1) as usize)*256+(vec_get_copy(&raw,2) as usize)*65536+(vec_get_copy(&raw,3) as usize)*16777216;
let mut bytes=vec_new::<u8>();let mut i=4usize;while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){Some(_)=>{return out(255,252,0);},None=>{}};i=i+1;}
let mut grants=vec_new::<r::Grant>();i=0;while i<4{let mut op=2u8;if i==0{op=1;}match vec_try_push(&mut grants,r::Grant{function:i,operation:op}){Some(_)=>{return out(255,252,0);},None=>{}};i=i+1;}
match text::from_bytes(bytes){Err(_)=>{return out(255,254,0);},Ok(s)=>{match checked(s,&grants){Err(e)=>{return out(e.phase,e.code,e.position.byte_offset);},Ok(p)=>{
let mut f=r::function_count(&p);i=0;while i<r::function_count(&p){if r::signature(&p,i).name.start==focus{f=i;}i=i+1;}if f==r::function_count(&p){return out(255,250,0);}
let mut result=out(0,0,0);i=0;while i<r::origin_count(&p){let x=r::origin(&p,i);if x.function==f{if x.kind==1{result.rigid=result.rigid+1;}else{result.fresh=result.fresh+1;}}i=i+1;}
i=0;while i<r::root_count(&p){let root=r::root_info(&p,i);if root.kind==3&&r::value(&p,root.index).function==f&&r::node(&p,root.index).kind==14{result.slots=result.slots+root.slots.count;
let mut j=0usize;while j<root.slots.count{result.caps=result.caps+r::type_info(&p,r::slot(&p,root.slots.start+j).type_id).capabilities.count;j=j+1;}}i=i+1;}
i=0;while i<r::call_count(&p){let call=r::call(&p,i);if r::value(&p,call.node).function==f{if call.reachable{result.reachable=result.reachable+1;}else{result.dead=result.dead+1;}}i=i+1;}
i=0;while i<r::exit_count(&p){if r::exit_info(&p,i).function==f{result.exits=result.exits+1;}i=i+1;}
match evaluation::from_checked(&p){Ok(_)=>{},Err(e)=>{result.input_code=e.code;result.input_at=e.at;}};
match plan::lower(p){Ok(_)=>{},Err(e)=>{result.plan_phase=e.phase;result.plan_code=e.code;result.plan_at=e.position.byte_offset;}};return result;
}};}};}
''').replace('FACTORY',factory_body)


def check(case,output):
    actual=protocol.decode(output)
    flow.require(protocol.exact(actual,protocol.returned(case['expected'])),case['id']+' result flow differs: '+str(actual))
    return actual['value']


def controls(case,value):
    names=[]
    for key in KEYS:
        bad=copy.deepcopy(value);bad[key]+=1
        try:check(case,json.dumps(protocol.returned(bad)))
        except ValueError:names.append(key)
        else:raise ValueError('accepted result flow mutation: '+key)
    bad=copy.deepcopy(value);bad['slots']=bool(bad['slots'])
    try:check(case,json.dumps(protocol.returned(bad)))
    except ValueError:names.append('boolean-slot-count')
    else:raise ValueError('accepted boolean slot count')
    return names


def accept(recorder,compiler,cc,result,*,factories=('explicit','source')):
    flow.require(factories and all(f in {'explicit','source'} for f in factories),'invalid result flow factory selection')
    result.update(status='incomplete',identity_capability_flow_verified=False,source_entry_verified=False,
                  user_execution_verified=False,cases=[],source_cases=[],controls=[])
    root=recorder.directory/'match-result-capabilities';root.mkdir()
    for factory in factories:
        project=root/factory;project.mkdir();(project/'main.cappu').write_text(driver(factory),encoding='utf8')
        manifest=project/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())
            +'\nstd='+json.dumps((ROOT/'stdlib/cappu.toml').as_posix())+'\n',encoding='utf8')
        binary=project/('query.exe' if os.name=='nt' else 'query')
        recorder.run([compiler,'build',manifest,'--cc',cc,'-o',binary,*QUERY_BUILD])
        isolated=project/'standalone';isolated.mkdir();native=isolated/binary.name;binary.replace(native)
        for case in fixtures():
            target=project/(case['id']+'.bin');target.write_bytes(encode(case));values=[]
            for mode,cmd in [('vm',[compiler,'run',manifest]),('native',[native])]:
                raw=recorder.run([*cmd,'--input',target,'--fuel','200000000'],cwd=isolated,env={**os.environ,'PATH':''} if mode=='native' else None)
                values.append(check(case,raw))
            flow.require(protocol.exact(*values),case['id']+' '+factory+' VM/native differ')
            if factory=='explicit' and case['id'] in ('C4301','C4302','C4312','C4314','C4318'):
                result['controls'].extend(case['id']+':'+name for name in controls(case,values[1]))
            result['cases' if factory=='explicit' else 'source_cases'].append(dict(id=case['id'],status='passed'))
    result.update(status='passed',identity_capability_flow_verified=True,source_entry_verified='source' in factories)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--factory',choices=('explicit','source','both'),default='both');args=p.parse_args(argv)
    def run(ctx):
        ctx.report['match_result_capabilities']={}
        factories=('explicit','source') if args.factory=='both' else (args.factory,)
        accept(ctx.recorder,args.cappu.resolve(),ctx.cc,ctx.report['match_result_capabilities'],factories=factories)
    report=verify.run_gates(args.output.resolve(),gates=(verify.Gate('match-result-capabilities',run,tools=('cc',)),),complete_acceptance=False)
    print('match-result-capabilities '+report['status'])
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':raise SystemExit(main())

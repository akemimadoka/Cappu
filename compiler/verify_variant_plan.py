"""Bind union state observations to the common evaluation plan's Checked owner.

This tests a cleanup input, not resource cleanup or user code generation.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_evaluation_plan as common
from compiler import verify_resource_flow as flow
from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_flow as union
from compiler import verify_variant_outputs as outputs
from compiler.verify_lexer import COMPILER_MANIFEST,digest,position, QUERY_BUILD

FIXTURES=ROOT/'compiler/fixtures/variants/evaluation-plan.json'


def references():
    return {c['id']:c for name in ('flow','outputs','tagged-refinements','tagged-capabilities')
            for c in protocol.decode((FIXTURES.parent/(name+'.json')).read_text(encoding='utf-8'))['cases']}


def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf-8'));refs=references()
    common.require(type(data.get('schema')) is int and data['schema']==1
                   and data.get('component')=='shared-variant-evaluation-plan','wrong variant plan manifest')
    rows=data['cases']
    common.require([c['id'] for c in rows]==[f'variant-plan-{i:02}' for i in range(18)],'missing variant plans')
    for c in rows:
        common.require(c['source']==refs[c['reference']]['source']
                       and hashlib.sha256(c['source'].encode()).hexdigest()==c['source_sha256'],'variant Source changed')
        common.require(all(type(g['function']) is int and type(g['operation']) is int for g in c['grants']),'invalid grants')
    return rows


def bridge_driver():
    source=union.driver()
    source='import compiler::resource_plan as plan;'+source
    fields='plan_ok:bool,actions:usize,steps:usize,bits:u8,'
    common.require(source.count('type Output = {')==1,'variant bridge output changed')
    source=source.replace('type Output = {','type Output = {'+fields)
    source=source.replace('return Output{','return Output{plan_ok:false,actions:0,steps:0,bits:0,')
    success='return Output{plan_ok:false,actions:0,steps:0,bits:0,error:None,'
    common.require(source.count(success)==1,'variant bridge success changed')
    source=source.replace(success,'return Output{plan_ok:mapped(&p),actions:plan::action_count(&p),steps:plan::step_count(&p),bits:plan::target_bits(&p),error:None,')
    source=source.replace('r::analyze(s,64,&grants)','plan::analyze(s,64,&grants)')
    source=source.replace('observe(&p,&raw,','observe(&p.checked,&raw,')
    source+='''
fn mapped(p:&plan::Program)->bool{
 let mut i=0usize;
 while i<r::boundary_count(&p.checked){let b=r::anchor(&p.checked,i);
  match plan::boundary_action(p,i){
   Some(at)=>{if at>=plan::action_count(p){return false;}let a=plan::action(p,at);
    if a.kind!=3 || a.index!=i || a.function!=b.function || a.byte_offset!=b.at{return false;}
   },None=>{if r::boundary(&p.checked,i).reachable{return false;}},
  };i=i+1;
 }
 return true;
}
'''
    return source


def check_bridge(case,reference,raw):
    expected=flow.expected_value(reference)
    expected.update(plan_ok=True,actions=sum(len(x) for x in case['functions']),
                    steps=sum(not x.startswith(('B','T:')) for f in case['functions'] for x in f),bits=64)
    common.require(protocol.exact(protocol.decode(raw),protocol.returned(expected)),
                   case['id']+': union state or same-owner Boundary mapping differs')


def consumer(recorder,compiler,cc,root,name,source):
    project=root/name;project.mkdir();(project/'main.cappu').write_text(source,encoding='utf-8',newline='\n')
    manifest=project/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
    target=project/'query.exe';recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD])
    standalone=project/'standalone';standalone.mkdir();copied=standalone/target.name;shutil.copy2(target,copied)
    return manifest,copied,dict(binary_sha256=digest(copied),c_sha256=digest(target.with_suffix('.c')))


def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',shared_variant_plan_verified=False,cleanup_verified=False,
                  user_resource_codegen_verified=False,compiler_sha256=digest(compiler),manifest_sha256=digest(FIXTURES),
                  cases=[],bridge=[],rejections=[],controls=[])
    root=recorder.directory/'variant-plan';root.mkdir()
    manifest,binary,result['consumer']=consumer(recorder,compiler,cc,root,'plan-consumer',common.driver())
    bridge,bridge_binary,result['bridge_consumer']=consumer(recorder,compiler,cc,root,'state-consumer',bridge_driver())
    refs={c['id']:c for c in union.fixtures()+outputs.fixtures()}
    for c in fixtures():
        folder=root/c['id'];folder.mkdir();path=folder/'input.bin';path.write_bytes(common.encode(c));seen=[]
        source=folder/'source.cappu';source.write_bytes(c['source'].encode())
        reference=references()[c['reference']]
        if reference.get('seed_exit')==0:recorder.run([compiler,'check',source],kind='decision_mismatch')
        for mode,command in [('vm',[compiler,'run',manifest]),('native',[binary])]:
            raw=recorder.run([*command,'--input',path,'--fuel','100000000'],cwd=binary.parent,
                             env={**os.environ,'PATH':''} if mode=='native' else None)
            (folder/(mode+'.json')).write_text(raw,encoding='utf-8',newline='\n');common.check(c,raw);seen.append(protocol.decode(raw))
        common.require(protocol.exact(*seen),'VM/native variant plan differs')
        for name in ('return-reserve','boundary-owner','source-place'):
            value=copy.deepcopy(seen[1]['value']);changed=False
            for i in range(value['counts']['a']):
                a=value[f'a{i}']
                if name=='return-reserve' and a['a']==2:a['a']=1;changed=True;break
                if name=='boundary-owner' and a['a']==3:a['d']=value['counts']['e'];changed=True;break
            if name=='source-place' and value['counts']['d']:
                value['p0']['g']=0;changed=True
            if not changed:continue
            try:common.validate(c,value)
            except (ValueError,IndexError,KeyError):result['controls'].append(c['id']+'-'+name)
            else:raise ValueError('accepted variant plan mutation '+name)
        result['cases'].append(dict(id=c['id'],reference=c['reference'],status='passed',input_sha256=digest(path),output_sha256=digest(folder/'native.json')))
        if c['reference'] not in refs:continue
        original=refs[c['reference']];state_path=folder/'state.bin';state_path.write_bytes(flow.encode(original))
        for mode,command in [('vm',[compiler,'run',bridge]),('native',[bridge_binary])]:
            raw=recorder.run([*command,'--input',state_path,'--fuel','100000000'],cwd=bridge_binary.parent,
                             env={**os.environ,'PATH':''} if mode=='native' else None)
            (folder/('state-'+mode+'.json')).write_text(raw,encoding='utf-8',newline='\n');check_bridge(c,original,raw)
        bad=protocol.decode(raw);bad['value']['plan_ok']=False
        try:check_bridge(c,original,json.dumps(bad))
        except ValueError:result['controls'].append(c['id']+'-lost-owner-mapping')
        else:raise ValueError('accepted lost owner mapping')
        result['bridge'].append(dict(id=c['id'],status='passed',input_sha256=digest(state_path),output_sha256=digest(folder/'state-native.json')))
    for c in refs.values():
        if 'error' not in c['expected']:continue
        folder=root/('rejected-'+c['id']);folder.mkdir();path=folder/'input.bin';path.write_bytes(common.encode(c))
        e=c['expected']['error'];wanted=protocol.returned(common.empty_value({'Some':dict(phase=e['phase'],code=e['code'],position=position(c['source'].encode(),e['byte_offset']))}))
        for mode,command in [('vm',[compiler,'run',manifest]),('native',[binary])]:
            raw=recorder.run([*command,'--input',path,'--fuel','100000000'],cwd=binary.parent,
                             env={**os.environ,'PATH':''} if mode=='native' else None)
            (folder/(mode+'.json')).write_text(raw,encoding='utf-8',newline='\n')
            common.require(protocol.exact(protocol.decode(raw),wanted),'variant rejection changed at plan entry: '+c['id'])
        result['rejections'].append(dict(id=c['id'],status='passed',input_sha256=digest(path)))
    result.update(status='passed',shared_variant_plan_verified=True)


def main(argv=None):
    import verify
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--cappu',type=Path,required=True)
    parser.add_argument('--cc');parser.add_argument('--output',type=Path);parser.add_argument('--timeout',type=float,default=600)
    args=parser.parse_args(argv)
    if args.timeout<=0:parser.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report['variant_plan']={};accept(ctx.recorder,compiler,ctx.cc,ctx.report['variant_plan'])
    previous=os.environ.get('CC')
    try:
        if args.cc:os.environ['CC']=args.cc
        report=verify.run_gates((args.output or ROOT/'build/variant-plan'/uuid.uuid4().hex).resolve(),args.timeout,
                               gates=(verify.Gate('variant-plan',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Variant plan',report['status'],'(checked plan, not resource execution)',flush=True)
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':raise SystemExit(main())

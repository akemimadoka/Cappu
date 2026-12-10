"""Check result storage effects on a Moves owner; not Checked or user execution."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_cell_effects as effects
from compiler import verify_match_result_types as types
from compiler import verify_scalar_reference as protocol

FIXTURES=ROOT/'compiler/fixtures/variants/match-result-effects.json'


def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf8'))
    effects.require(data['schema']==1 and data['component']=='match-result-effects'
                    and data['scope']=='moves-owner-effects-not-capability-flow-or-user-execution','wrong result effects scope')
    cases=data['cases']
    effects.require([c['id'] for c in cases]==[f'C{i}' for i in range(4200,4209)],'wrong result effects registry')
    for case in cases:
        effects.require(hashlib.sha256(case['source'].encode()).hexdigest()==case['source_sha256'],'frozen result Source changed')
        effects.require(case['queries'] and 'unsupported' not in case,'incomplete result effects prior')
        effects.require(all('project_cells' not in query or query['project_cells'] for query in case['queries']),'empty projected oracle')
        pending=list(case['queries'])
        while pending:
            value=pending.pop()
            if type(value) is dict:
                if 'text' in value:effects.offset(case['source'].encode(),value)
                pending.extend(value.values())
            elif type(value) is list:pending.extend(value)
    return cases


def driver():
    text=effects.driver().replace('resource_flow as r;', 'resource_moves as r;import compiler::resource_flow as flow;')
    text=text.replace('&r::Checked','&r::Moves').replace('r::Grant','flow::Grant')
    text=text[:text.index(' match text::from_bytes(bytes)')]
    inner='let mut rows=vec_new::<Row>();if !dump(&c,&mut rows){return out(255,251,0,&empty);}return out(0,0,0,&rows);'
    for expression,name in reversed([('model::analyze_results(source)','model'),('contracts::resolve(model,64)','p'),('r::check(p)','c')]):
        inner=('match '+expression+'{Err(e)=>{return out(e.phase as usize,e.code as usize,e.position.byte_offset,&empty);},Ok('+name+')=>{'+inner+'},};')
    return (text+' match text::from_bytes(bytes){Err(_)=>{return out(255,254,0,&empty);},Ok(source)=>{'+inner+'},};}\n'
            +'import compiler::resource_model as model;import compiler::resource_contracts as contracts;\n')


def accept(recorder,compiler,cc,result):
    effects.accept(recorder,compiler,cc,result,name='match-result-effects',cases=fixtures(),query=driver())
    result.update(status='incomplete',capability_flow_verified=False,user_execution_verified=False,guards=[])
    root=recorder.directory/'match-result-effects';project=root/'guard';project.mkdir()
    (project/'main.cappu').write_text(types.guard_driver(),encoding='utf8')
    manifest=project/'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(effects.COMPILER_MANIFEST.as_posix())+'\n')
    native=root/'standalone'/('guard.exe' if os.name=='nt' else 'guard')
    recorder.run([compiler,'build',manifest,'-o',native,'--cc',cc,*effects.QUERY_BUILD])
    for case in fixtures():
        source=root/case['id']/'source.cappu';source.write_bytes(case['source'].encode())
        expected=types.guard_expected(case['source'].encode().index(b'match '))
        for mode,cmd in [('vm',[compiler,'run',manifest]),('native',[native])]:
            stdout=recorder.run([*cmd,'--input',source,'--fuel','150000000'],cwd=native.parent,
                               env={**os.environ,'PATH':''} if mode=='native' else None)
            effects.require(protocol.exact(protocol.decode(stdout),protocol.returned(expected)),case['id']+' owner guard changed')
        result['guards'].append(case['id'])
    result['status']='passed'


def main(argv=None):
    import verify
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    def run(ctx):
        ctx.report['match_result_effects']={}
        accept(ctx.recorder,args.cappu.resolve(),ctx.cc,ctx.report['match_result_effects'])
    report=verify.run_gates(args.output.resolve(),gates=(verify.Gate('match-result-effects',run,tools=('cc',)),),complete_acceptance=False)
    print('match-result-effects '+report['status'])
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]

if __name__=='__main__':raise SystemExit(main())

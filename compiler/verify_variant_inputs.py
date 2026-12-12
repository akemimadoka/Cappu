"""Verify distinct conditional input identities, exact routes and consumption."""
import argparse
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_resource_flow as flow
from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_flow as union
from compiler import verify_variant_routes as routes
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD

FIXTURES = ROOT/'compiler/fixtures/variants/conditional-inputs.json'


def fixtures():
    d = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    flow.require(type(d.get('schema')) is int and d['schema'] == 1
                 and d['component'] == 'variant-conditional-inputs'
                 and d['range'] == 'C2600-C2699', 'invalid conditional input scope')
    cases, probes = d['cases'], d['probes']
    flow.require([c['id'] for c in cases] == [f'C{i}' for i in range(2600, 2646)]
                 and len({c['name'] for c in cases}) == 46, 'missing conditional input cases')
    flow.require([c['id'] for c in probes] == ['seventieth-input-origin'], 'missing wide input identity')
    for c in cases+probes:
        flow.require(type(c['bits']) is int and c['bits'] == 64 and type(c['seed_exit']) is int
                     and c['seed_exit'] in (0, 1, 2) and len(c['queries']) <= 8, 'invalid target/reference/query capacity')
        flow.require(type(c.get('fuel',50000000)) is int and 50000000 <= c.get('fuel',50000000) <= 100000000, 'invalid bounded execution budget')
        for q in c['queries']:
            flow.require(set(q) == {'kind', 'index', 'aux'} and q['kind'] in (14, 15, 16, 17)
                         and all(type(v) is int and v >= 0 for v in q.values()), 'invalid input owner observation')
    return cases, probes


def driver():
    source=routes.driver();point=' if kind==1 && i<r::primitive_count(p)'
    observe=''' if kind==14 && i<r::function_count(p){let f=r::contract(p,i);let mut conditional=0usize;let mut origins=0usize;let mut j=0usize;
 while j<f.inputs.count{if r::conditional_input(p,f.inputs.start+j){conditional=conditional+1;}j=j+1;}
 j=0;while j<r::origin_count(p){let x=r::origin(p,j);if x.kind==1 && x.function==i{origins=origins+1;}j=j+1;}
 let mut exclusive=false;if f.inputs.count>1{exclusive=r::exclusive_inputs(p,f.inputs.start,f.inputs.start+1);}
 return row(f.inputs.count,conditional,origins,f.outputs.count,exclusive);
 }
 if kind==15 && i<r::function_count(p){let f=r::contract(p,i);if aux>=f.inputs.count{return empty();}let id=f.inputs.start+aux;let leaf=r::leaf(p,id);let mut last=0usize;
 if leaf.path.count!=0{last=r::contract_path(p,leaf.path.start+leaf.path.count-1);}return row(leaf.parameter-r::signature(p,i).parameters.start,leaf.path.count,last,leaf.consumed.count,r::conditional_input(p,id));
 }
 if kind==16 && i<r::function_count(p){let f=r::contract(p,i);let mut ordinal=0usize;let mut j=0usize;
 while j<r::route_count(p){let x=r::route_info(p,j);if x.function==i{if ordinal==aux{
 return row(x.input-f.inputs.start,x.output-f.outputs.start,x.at,r::source_byte(p,x.at) as usize,r::conditional_input(p,x.input));}ordinal=ordinal+1;}j=j+1;}return empty();
 }
 if kind==17 && i<r::function_count(p){let f=r::contract(p,i);let a=aux/256;let b=aux%256;
 if a>=f.inputs.count || b>=f.inputs.count{return empty();}return row(a,b,r::leaf(p,f.inputs.start+a).path.count,r::leaf(p,f.inputs.start+b).path.count,r::exclusive_inputs(p,f.inputs.start+a,f.inputs.start+b));
 }
'''
    flow.require(source.count(point)==1,'input observer insertion point changed')
    return source.replace(point,observe+point)


def accept(recorder,compiler,cc,result):
    cases,probes=fixtures()
    result.update(conditional_input_routes_verified=False, optional_input_consumption_verified=False,
                  partial_input_coverage_verified=False, two_tagged_endpoints_verified=False)
    union.accept(recorder,compiler,cc,result,cases=cases+probes,directory='variant-conditional-inputs',observer=driver())
    result['probes']=result['cases'][len(cases):];result['cases']=result['cases'][:len(cases)]
    root=recorder.directory/'variant-conditional-inputs';result['owner_controls']=[]
    for name,body,code in (
        ('private-input-conditions','import compiler::resource_contracts as c;fn bad(p:&c::Contracts){let _=p.data.input_cases;}fn main(){}','E1012'),
        ('input-leaves-not-checked','import compiler::resource_contracts as c;import compiler::resource_flow as f;fn bad(p:Vec<c::Leaf>)->f::Checked{return p;}fn main(){}','E2001'),
    ):
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text(body,encoding='utf8',newline='\n');manifest=folder/'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8',newline='\n');target=folder/'forbidden.exe'
        for command in ([compiler,'check',manifest],[compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]):
            raw=recorder.run(command,expected=1);flow.require('error['+code+']' in raw and not target.exists() and not target.with_suffix('.c').exists(),'input metadata forged checked owner')
        result['owner_controls'].append(name)
    result.update(conditional_input_routes_verified=True,optional_input_consumption_verified=True,
                  partial_input_coverage_verified=True)
    from compiler import verify_variant_transfers
    result['two_tagged_endpoints'] = {}
    verify_variant_transfers.accept(recorder, compiler, cc, result['two_tagged_endpoints'])
    result['two_tagged_endpoints_verified'] = result['two_tagged_endpoints']['two_tagged_endpoints_verified']


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',required=True,type=Path);p.add_argument('--cc');p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),input_manifest_sha256=digest(FIXTURES),variant_conditional_inputs={});accept(ctx.recorder,tool,ctx.cc,ctx.report['variant_conditional_inputs'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        folder=(args.output or ROOT/'build/variant-conditional-inputs'/uuid.uuid4().hex).resolve()
        report=verify.run_gates(folder,args.timeout,gates=(verify.Gate('variant-conditional-inputs',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Conditional variant inputs',report['status'],'(not partial ordinary-output coverage or user codegen)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())

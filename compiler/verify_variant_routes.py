"""Verify original identities routed into mutually exclusive finite outputs."""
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
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD

FIXTURES = ROOT/'compiler/fixtures/variants/original-routes.json'


def fixtures():
    d = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    flow.require(type(d.get('schema')) is int and d['schema'] == 1
                 and d['component'] == 'variant-original-output-routes'
                 and d['range'] == 'C2500-C2599', 'invalid original route scope')
    rows, probes = d['cases'], d['probes']
    flow.require([c['id'] for c in rows] == [f'C{i}' for i in range(2500, 2544)]
                 and len({c['name'] for c in rows}) == 44, 'missing original route cases')
    flow.require([c['id'] for c in probes] == ['seventieth-original-route'], 'missing high original route')
    for c in rows+probes:
        flow.require(type(c['bits']) is int and c['bits'] == 64 and type(c['seed_exit']) is int
                     and c['seed_exit'] in (0, 1, 2) and len(c['queries']) <= 8, 'invalid target or query capacity')
        for q in c['queries']:
            flow.require(set(q) == {'kind', 'index', 'aux'} and q['kind'] in (12, 13)
                         and all(type(v) is int and v >= 0 for v in q.values()), 'invalid route view query')
    return rows, probes


def driver():
    source = flow.driver();point = ' if kind==1 && i<r::primitive_count(p)'
    observe = ''' if kind==12 && i<r::function_count(p){
 let f=r::contract(p,i);let mut routes=0usize;let mut rigid=0usize;let mut j=0usize;
 while j<r::route_count(p){if r::route_info(p,j).function==i{routes=routes+1;}j=j+1;}
 j=0;while j<r::origin_count(p){let x=r::origin(p,j);if x.function==i && x.kind==1{rigid=rigid+1;}j=j+1;}
 let mut single=false;if f.inputs.count!=0{match r::leaf(p,f.inputs.start).destination{Some(_)=>{single=true;},None=>{},};}
 return row(routes,f.inputs.count,f.outputs.count,rigid,single);
 }
 if kind==13 && i<r::function_count(p){let f=r::contract(p,i);let mut j=0usize;let mut ordinal=0usize;
 while j<r::route_count(p){let x=r::route_info(p,j);if x.function==i{
 if ordinal==aux{let leaf=r::leaf(p,x.output);let mut last=0usize;if leaf.path.count!=0{last=r::contract_path(p,leaf.path.start+leaf.path.count-1);}
 return row(x.input-f.inputs.start,x.output-f.outputs.start,leaf.path.count,last,r::conditional_output(p,x.output));}ordinal=ordinal+1;}j=j+1;}
 return empty();
 }
'''
    flow.require(source.count(point) == 1, 'route consumer insertion point changed')
    return source.replace(point, observe+point)


def accept(recorder, compiler, cc, result):
    cases, probes = fixtures()
    result.update(finite_original_output_routes_verified=False, conditional_input_routes_verified=False)
    union.accept(recorder, compiler, cc, result, cases=cases+probes,
                 directory='variant-original-routes', observer=driver())
    result['probes'] = result['cases'][len(cases):];result['cases'] = result['cases'][:len(cases)]
    root = recorder.directory/'variant-original-routes';result['owner_controls'] = []
    for name, body, code in (
        ('routes-not-checked', 'import compiler::resource_contracts as c;import compiler::resource_flow as f;fn bad(p:Vec<c::Route>)->f::Checked{return p;}fn main(){}', 'E2001'),
        ('private-route-table', 'import compiler::resource_contracts as c;fn bad(p:&c::Contracts){let _=p.data.routes;}fn main(){}', 'E1012'),
    ):
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text(body,encoding='utf8',newline='\n')
        manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8',newline='\n');target=folder/'forbidden.exe'
        for command in ([compiler,'check',manifest],[compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]):
            raw=recorder.run(command,expected=1);flow.require('error['+code+']' in raw and not target.exists() and not target.with_suffix('.c').exists(),'route records forged checked owner')
        result['owner_controls'].append(name)
    from compiler import verify_leaf_routes
    result['leaf_routes'] = {}
    verify_leaf_routes.accept(recorder,compiler,cc,result['leaf_routes'])
    result['finite_original_output_routes_verified'] = True


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',required=True,type=Path);p.add_argument('--cc');p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),route_manifest_sha256=digest(FIXTURES),variant_original_routes={});accept(ctx.recorder,tool,ctx.cc,ctx.report['variant_original_routes'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        folder=(args.output or ROOT/'build/variant-original-routes'/uuid.uuid4().hex).resolve()
        report=verify.run_gates(folder,args.timeout,gates=(verify.Gate('variant-original-routes',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Original variant output routes',report['status'],'(conditional input coverage checked separately; user cleanup/codegen pending)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())

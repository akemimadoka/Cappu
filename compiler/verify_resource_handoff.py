"""Actual Checked producer and read-only cleanup consumer interface; no cleanup execution."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_resource_flow as flow
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD
from compiler.verify_query_batch import vm_queries

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/handoff.json'


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    flow.require(type(data.get('schema')) is int and data['schema'] == 1
                 and data.get('component') == 'resource-checked-handoff'
                 and data.get('range') == 'C1700-C1749', 'wrong handoff manifest')
    cases = data['cases']
    flow.require([c['id'] for c in cases] == [f'C{i}' for i in range(1700, 1717)]
                 and len({c['name'] for c in cases}) == 17, 'incomplete handoff matrix')
    cases = cases + scale_cases()
    for c in cases:
        flow.require(type(c['bits']) is int and c['bits'] == 64 and len(c['queries']) <= flow.QUERIES
                     and len(c['grants']) <= flow.GRANTS, 'handoff observer capacity exceeded')
        for q in c['queries']:
            flow.require(set(q) == {'kind', 'index', 'aux'}
                         and all(type(x) is int and x >= 0 for x in q.values())
                         and q['kind'] in {*range(1, 15), 17, 18, 19}, 'invalid handoff query')
        if 'queries' in c['expected']:
            flow.require(len(c['queries']) == len(c['expected']['queries']), 'missing handoff oracle')
    return cases


def scale_cases():
    # Source hashes and 13 Cells / 10 anchors / 130 states per function were
    # frozen independently before the representation repair. No F0-generated
    # observation is used to choose these expectations or the 2e9 fuel budget.
    hashes = ('174982edd2cde9db2a07e304a4708341c3da06753767b53d369b53412214393e',
              'a42002782feea1e6b2d481a61a0490dff4cc52e6d4405199785cb22d6f6ad9f5',
              '07990578bcccac8697dd3a81110e237947265d532429bf548ca2d2e55d59bf4e')
    cases = []
    for offset, (count, sha) in enumerate(zip((1, 120, 300), hashes)):
        body = ''.join(f'let a{i}=C{{x:{i}}};' for i in range(4)) + 'return 0;'
        functions = ['fn %s()->i32{%s}' % ('main' if i == count-1 else f'f{i}', body) for i in range(count)]
        source = 'type C = {x:i32};\n' + '\n'.join(functions) + '\n'
        import hashlib
        flow.require(hashlib.sha256(source.encode()).hexdigest() == sha, 'scale source changed')
        def row(a=0, b=0, c=0, d=0, flag=False, found=True):
            return dict(found=found, a=a, b=b, c=c, d=d, flag=flag)
        queries = [dict(kind=3, index=0, aux=0), dict(kind=14, index=0, aux=0)]
        expected = [row(13*count, 13*count, 4*count, 10*count), row(8, 130*count, 4*count, 10*count)]
        for function in (0, count//2, count-1):
            queries.append(dict(kind=18, index=function, aux=0))
            expected.append(row(13*function, 13, 130, 10))
        queries.append(dict(kind=19, index=0, aux=13))
        expected.append(row(found=False))
        cases.append(dict(id=f'C{1717+offset}', name=f'function-local-states-{count}', source=source,
                          bits=64, grants=[], queries=queries, fuel=2000000000,
                          expected=dict(queries=expected)))
    return cases


def driver():
    # Reuse only the byte transport and strict result shape. This separately
    # compiled consumer can reach producer data solely through &Checked.
    source = flow.driver()
    before, remaining = source.split('fn observe(', 1)
    _, after = remaining.split('fn failure(', 1)
    return before + '''fn projection_place(p:&r::Checked,end:usize)->Option<usize>{
 let mut i=0usize;while i<r::value_count(p){let n=r::node(p,i);if n.kind==9 && n.end==end{return r::value(p,i).place;}i=i+1;}return None;
}
fn local_place(p:&r::Checked,local:usize)->Option<usize>{
 let mut i=0usize;while i<r::place_count(p){let x=r::place_info(p,i);if x.kind==2 && x.root==local{match x.parent{None=>{return Some(i);},Some(_)=>{},};}i=i+1;}return None;
}
fn init_code(p:&r::Checked,b:usize,cell:usize)->usize{
 match r::boundary_state(p,b,cell){Some(flag)=>{return (flag as usize)+1;},None=>{return 0;},};
}
fn observe(p:&r::Checked,raw:&Vec<u8>,q:usize)->Snapshot{
 if q>=(vec_get_copy(raw,321) as usize){return empty();}let at=322+q*9;let kind=vec_get_copy(raw,at);let i=u32_at(raw,at+1);let aux=u32_at(raw,at+5);
 if kind==1{return row(r::function_count(p),r::parameter_count(p),r::local_count(p),r::value_count(p),false);}
 if kind==2{return row(r::scope_count(p),r::statement_count(p),r::constructor_count(p),r::initializer_count(p),false);}
 if kind==3{return row(r::place_count(p),r::cell_count(p),r::member_count(p),r::boundary_count(p),false);}
 if kind==4{return row(r::field_count(p),r::leaf_count(p),r::contract_path_count(p),r::discharged_count(p),false);}
 if kind==5 && i<r::function_count(p){let s=r::signature(p,i);return row(s.body,s.parameters.start,s.parameters.count,s.result_type,r::external(p,i));}
 if kind==6 && i<r::local_count(p){let x=r::local(p,i);return row(x.statement,x.function,x.type_id,0,false);}
 if kind==7{match projection_place(p,i){Some(place)=>{let x=r::place_info(p,place);let mut step=0usize;let mut found=false;match r::place_step(p,place,aux){Some(s)=>{step=s+1;found=true;},None=>{},};return row(x.kind as usize,x.root,r::place_depth(p,place),step,found);},None=>{},};}
 if kind==8{match projection_place(p,i){Some(a)=>{match projection_place(p,aux){Some(b)=>{return row(r::place_depth(p,a),r::place_depth(p,b),r::place_info(p,a).type_id,r::place_info(p,b).type_id,r::same_place(p,a,b));},None=>{},};},None=>{},};}
 if kind==9 || kind==10 || kind==17{
  let mut local=0usize;if kind==17{local=1;}
  match local_place(p,local){Some(place)=>{let cell=r::place_cell(p,place);let mut b=0usize;while b<r::boundary_count(p){let anchor=r::anchor(p,b);if (anchor.kind as usize)==aux && anchor.at==i{let snapshot=r::boundary(p,b);let code=init_code(p,b,cell);if code==0{return empty();}let current=code-1;
   if kind==10{let children=r::cell(p,cell).children;let mut first=0usize;let mut second=0usize;if children.count>0{first=init_code(p,b,children.start);}if children.count>1{second=init_code(p,b,children.start+1);}return row(current,first,second,children.count,snapshot.reachable);}
   let mut statement=0usize;match anchor.statement{Some(s)=>{statement=s+1;},None=>{},};return row(anchor.kind as usize,anchor.scope,statement,current,snapshot.reachable);
  }b=b+1;}},None=>{},};
 }
 if kind==11 && i<r::scope_count(p){let x=r::scope(p,i);let mut parent=0usize;let mut has=false;match x.parent{Some(s)=>{parent=s+1;has=true;},None=>{},};return row(x.function,parent,x.members.start,x.members.count,has);}
 if kind==12 && i<r::scope_count(p){let block=r::scope_statements(p,i);if aux<block.count{let id=r::link(p,block.start+aux);let s=r::statement(p,id);let mut item=0usize;match s.item{Some(n)=>{item=n+1;},None=>{},};return row(id,s.kind as usize,item,s.byte_offset,false);}}
 if kind==13 && i<r::scope_count(p){let members=r::scope(p,i).members;if aux<members.count{let id=r::member(p,members.start+aux);let x=r::place_info(p,id);return row(id,x.kind as usize,x.root,x.type_id,false);}}
 if kind==14{return row(r::type_count(p),r::state_count(p),r::member_count(p),r::boundary_count(p),false);}
 if kind==18 && i<r::function_count(p){let cells=r::function_cells(p,i);let mut states=0usize;let mut boundaries=0usize;let mut b=0usize;
  while b<r::boundary_count(p){if r::anchor(p,b).function==i{states=states+r::boundary(p,b).states.count;boundaries=boundaries+1;}b=b+1;}
  return row(cells.start,cells.count,states,boundaries,false);
 }
 if kind==19{match r::boundary_state(p,i,aux){Some(flag)=>{return row(flag as usize,0,0,0,r::boundary(p,i).reachable);},None=>{return empty();},};}
 return empty();
}
fn failure(''' + after


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', checked_consumer_verified=False, cleanup_verified=False,
                  user_codegen_verified=False, manifest_sha256=digest(FIXTURES), cases=[], mutations=0,
                  protocol_controls=[], owner_controls=[])
    root = recorder.directory / 'resource-handoff'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    project = root / 'consumer'
    project.mkdir()
    (project / 'main.cappu').write_text(driver(), encoding='utf-8', newline='\n')
    manifest = project / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    target = project / ('consumer.exe' if os.name == 'nt' else 'consumer')
    recorder.run([compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD])
    copied = standalone / target.name
    shutil.copy2(target, copied)
    result['consumer'] = dict(c_sha256=digest(target.with_suffix('.c')), binary_sha256=digest(copied))
    prepared = []
    for case in fixtures():
        folder = root / case['id']
        folder.mkdir()
        path = folder / 'input.bin'
        path.write_bytes(flow.encode(case))
        if int(case['id'][1:]) >= 1713:
            source = folder / 'source.cappu'
            source.write_text(case['source'], encoding='utf-8', newline='\n')
            recorder.run([compiler, 'check', source], kind='decision_mismatch')
        prepared.append((case, folder, path))
    vm_outputs = vm_queries(recorder, compiler, manifest, standalone,
                            [['--input', path, '--fuel', str(case.get('fuel', 50000000))]
                             for case, _, path in prepared])
    for (case, folder, path), vm_raw in zip(prepared, vm_outputs):
        outputs = []
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            raw = vm_raw if mode == 'vm' else recorder.run(
                [*command, '--input', path, '--fuel', str(case.get('fuel', 50000000))],
                cwd=standalone, env={**os.environ, 'PATH': ''})
            value = flow.check(case, raw)
            outputs.append(protocol.decode(raw))
            (folder / (mode + '.json')).write_text(raw, encoding='utf-8', newline='\n')
            if mode == 'native':
                result['mutations'] += flow.negative_controls(case, value)
                for replacement in (False, 0.0):
                    bad = protocol.decode(raw)
                    bad['choices_used'] = replacement
                    try:
                        flow.check(case, json.dumps(bad))
                    except ValueError:
                        result['protocol_controls'].append(case['id'] + '-' + repr(replacement))
                    else:
                        raise ValueError('noninteger protocol choice count accepted')
        flow.require(protocol.exact(outputs[0], outputs[1]), 'VM/native consumer differs')
        result['cases'].append(dict(id=case['id'], status='passed', input_sha256=digest(path),
                                    output_sha256=digest(folder / 'native.json')))
    for name, module, owner in [('prepared', 'resource_storage', 'Prepared'),
                                 ('contracts', 'resource_contracts', 'Contracts'),
                                 ('moves', 'resource_moves', 'Moves')]:
        folder = root / name
        folder.mkdir()
        (folder / 'main.cappu').write_text('import compiler::resource_flow as r;import compiler::'
            + module + ' as other;fn consume(p:&r::Checked)->usize{return r::place_count(p);}'
            + 'fn bad(p:&other::' + owner + ')->usize{return consume(p);}fn main(){}', encoding='utf-8')
        m = folder / 'cappu.toml'
        m.write_text(manifest.read_text(encoding='utf-8'), encoding='utf-8')
        target = folder / 'forbidden.exe'
        for command in ([compiler, 'check', m], [compiler, 'build', m, '-o', target, '--cc', cc, *QUERY_BUILD]):
            out = recorder.run(command, expected=1)
            flow.require('error[E2001]' in out and not target.exists() and not target.with_suffix('.c').exists(),
                         'unchecked producer reached consumer')
        result['owner_controls'].append(name)
    from compiler import verify_resource_target
    result['target'] = {}
    verify_resource_target.accept(recorder,compiler,cc,result['target'])
    result.update(status='passed', checked_consumer_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--cc')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), resource_handoff={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['resource_handoff'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/resource-handoff' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout,
            gates=(verify.Gate('resource-handoff', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Resource handoff', report['status'], '(checked consumer, not cleanup execution)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

"""Actual Checked for ordinary/local linear unions; no resource code generation."""
import argparse
import copy
import json
import os
import re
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

FIXTURES = ROOT / 'compiler/fixtures/variants/flow.json'


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    flow.require(type(data.get('schema')) is int and data['schema'] == 1
        and data.get('component') == 'variant-checked-flow' and data.get('range') == 'C1850-C1899', 'invalid checked union scope')
    rows = data['cases']
    flow.require([c['id'] for c in rows] == [f'C{i}' for i in range(1850, 1883)]
        and len({c['name'] for c in rows}) == 33, 'incomplete checked union matrix')
    for c in rows:
        flow.require(type(c['bits']) is int and c['bits'] == 64 and len(c['queries']) <= 8 and len(c['grants']) <= 64,
                     'checked union query capacity exceeded')
        for q in c['queries']:
            flow.require(set(q) == {'kind', 'index', 'aux'} and all(type(v) is int and v >= 0 for v in q.values())
                         and 1 <= q['kind'] <= 10, 'invalid checked member query')
    return rows


def driver():
    source = flow.driver()
    point = ' if kind==1 && i<r::primitive_count(p)'
    member = ''' if kind==9 || kind==10{
  let nested=kind==10;let kind=aux/16;let local=aux%16;let mut root=r::member_root_count(p);let mut j=0usize;
  while j<r::member_root_count(p){let x=r::member_root(p,j);if x.kind==2 && x.index==local{root=j;}j=j+1;}
  let mut fact:Option<usize>=None;j=0;while j<r::union_count(p){let f=r::union_info(p,j);if f.root==root && ((!nested && f.path.count==0)||(nested && f.path.count==1)){fact=Some(j);}j=j+1;}
  let mut selected:Option<usize>=None;j=0;while j<r::cell_count(p){let c=r::cell(p,j);match c.parent{None=>{let place=r::place_info(p,c.place);if place.kind==2 && place.root==local{selected=Some(j);}},Some(_)=>{},};j=j+1;}
  match selected{Some(cell)=>{match fact{Some(f)=>{let mut chosen=cell;let mut path=0usize;
    if nested{let range=r::union_info(p,f).path;if range.start>=r::union_path_count(p){return empty();}let field=r::union_path_at(p,range.start);path=field+1;let children=r::cell(p,cell).children;let mut k=0usize;let mut found=false;while k<children.count{match r::cell(p,children.start+k).field{Some(real)=>{if real==field{chosen=children.start+k;found=true;}},None=>{},};k=k+1;}if !found{return empty();}}
    j=0;while j<r::boundary_count(p){let anchor=r::anchor(p,j);if (anchor.kind as usize)==kind && anchor.at==i{
    let b=r::boundary(p,j);let mut mask=0usize;let mut bit=1usize;let mut k=0usize;let count=r::union_info(p,f).members.count;
    if count>63{return empty();}while k<count{if r::member_possible(p,j,f,k){mask=mask+bit;}k=k+1;if k<count{bit=bit*2;}}
    if nested{mask=path;}match r::boundary_state(p,j,chosen){Some(flag)=>{return row(flag as usize,r::presence_at(p,j,chosen) as usize,r::selection_at(p,j,f) as usize,mask,b.reachable);},None=>{return empty();},};
  }j=j+1;}},None=>{},};},None=>{},};
  return empty();
 }
'''
    flow.require(source.count(point) == 1, 'checked consumer insertion point changed')
    outputs = ''' if kind==11 && i<r::function_count(p){
  let f=r::contract(p,i);if aux>=f.outputs.count{return empty();}
  let mut count=0usize;let mut j=0usize;while j<f.outputs.count{if r::conditional_output(p,f.outputs.start+j){count=count+1;}j=j+1;}
  let leaf=f.outputs.start+aux;return row(f.inputs.count,f.outputs.count,count,r::leaf(p,leaf).path.count,r::conditional_output(p,leaf));
 }
'''
    return source.replace(point, member + outputs + point)


def accept(recorder, compiler, cc, result, *, cases=None, directory='variant-flow', observer=None):
    result.update(status='incomplete', checked_union_flow_verified=False, cleanup_verified=False,
                  user_union_codegen_verified=False, public_linear_union_routes_verified=False,
                  cases=[], mutations=0, protocol_controls=[], reference_decisions=[])
    root = recorder.directory / directory
    root.mkdir()
    isolated = root / 'standalone'
    isolated.mkdir()
    project = root / 'consumer'
    project.mkdir()
    (project / 'main.cappu').write_text(driver() if observer is None else observer, encoding='utf-8', newline='\n')
    manifest = project / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8', newline='\n')
    binary = project / ('consumer.exe' if os.name == 'nt' else 'consumer')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    copied = isolated / binary.name
    shutil.copy2(binary, copied)
    result['consumer'] = dict(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(copied))
    for case in fixtures() if cases is None else cases:
        folder = root / case['id']
        folder.mkdir()
        raw = folder / 'input.bin'
        raw.write_bytes(flow.encode(case))
        source = folder / 'source.cappu'
        source.write_bytes(case['source'].encode())
        outputs = []
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            out = recorder.run([*command, '--input', raw, '--fuel', str(case.get('fuel', 50000000))], cwd=isolated,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            value = flow.check(case, out)
            outputs.append(protocol.decode(out))
            (folder / (mode + '.json')).write_text(out, encoding='utf-8', newline='\n')
            if mode == 'native':
                result['mutations'] += flow.negative_controls(case, value)
                for replacement in (False, 0.0):
                    bad = protocol.decode(out)
                    bad['choices_used'] = replacement
                    try:
                        flow.check(case, json.dumps(bad))
                    except ValueError:
                        result['protocol_controls'].append(case['id'] + '-' + repr(replacement))
                    else:
                        raise ValueError('noninteger result protocol accepted')
        flow.require(protocol.exact(outputs[0], outputs[1]), 'VM/native Checked union differs')
        reference = recorder.run([compiler, 'check', source], expected=case['seed_exit'], kind='reference_decision_mismatch')
        if 'seed_diagnostics' in case:
            flow.require(re.findall(r'error\[(E\d+)\]', reference) == case['seed_diagnostics'], 'reference diagnostic changed')
        result['reference_decisions'].append(dict(id=case['id'], status='passed', exit=case['seed_exit'],
            scope=case.get('reference_scope', 'same source decision')))
        result['cases'].append(dict(id=case['id'], status='passed', input_sha256=digest(raw),
            source_sha256=digest(source), output_sha256=digest(folder / 'native.json')))
    from compiler import verify_union_cleanup_witness
    result['union_cleanup_witness'] = {}
    verify_union_cleanup_witness.accept(recorder, compiler, cc, result['union_cleanup_witness'],
                                       directory=Path(directory) / 'union-cleanup-witness')
    result.update(status='passed', checked_union_flow_verified=True)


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
        ctx.report.update(compiler_sha256=digest(compiler), variant_flow_manifest_sha256=digest(FIXTURES), variant_flow={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['variant_flow'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/variant-flow' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('variant-flow', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Checked local union flow', report['status'], '(not user union code generation)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

"""Observe current-tag branch states, short-circuit effects and false loop exits."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_variant_state as states
from compiler import verify_resource_moves as moves
from compiler import verify_resource_storage as storage
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD
from compiler.verify_query_batch import vm_queries

FIXTURES = ROOT/'compiler/fixtures/variants/tagged-refinements.json'


def require(test, message):
    if not test:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'tagged-refinements'
            and data.get('range') == 'C2300-C2399', 'wrong refinement scope')
    cases, probes = data['cases'], data['probes']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(2300, 2348)]
            and len({c['name'] for c in cases}) == 48, 'incomplete branch matrix')
    require([c['id'] for c in probes] == ['seventieth-refinement', 'seventy-case-composition'], 'missing wide branch/composition probes')
    for c in cases+probes:
        require(type(c['bits']) is int and c['bits'] == 64 and type(c['host']) is bool
                and type(c['seed_exit']) is int and c['seed_exit'] in (0, 1, 2), 'invalid refinement target/reference')
        require(len(c['queries']) <= 8 and all(len(q['path']) <= 8 for q in c['queries']), 'refinement query capacity exceeded')
        require(type(c.get('fuel', 100000000)) is int and 100000000 <= c.get('fuel', 100000000) <= 500000000, 'invalid bounded execution budget')
        for q in c['queries']:
            require(set(q) == {'kind', 'at', 'root_kind', 'root', 'path'} and all(type(x) is int and x >= 0 for x in [q['kind'], q['at'], q['root_kind'], q['root'], *q['path']]), 'invalid source/state identity')
    return cases, probes


def flow_driver():
    return '''import compiler::source as text;import compiler::resource_flow as flow;
type Diagnostic = {phase:u8,code:u8,at:usize};
fn main()->Diagnostic{let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);
 if status!=0{return Diagnostic{phase:255,code:status,at:0};}if vec_len(&raw)==0{return Diagnostic{phase:255,code:252,at:0};}
 let host=vec_get_copy(&raw,0);if host>1{return Diagnostic{phase:255,code:252,at:0};}
 let mut bytes=vec_new::<u8>();let mut i=1usize;while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return Diagnostic{phase:255,code:7,at:0};},};i=i+1;}
 let mut grants=vec_new::<flow::Grant>();if host==1{
 match vec_try_push(&mut grants,flow::Grant{function:0,operation:1}){None=>{},Some(_)=>{return Diagnostic{phase:255,code:7,at:0};},};
 match vec_try_push(&mut grants,flow::Grant{function:1,operation:2}){None=>{},Some(_)=>{return Diagnostic{phase:255,code:7,at:0};},};}
 match text::from_bytes(bytes){Err(_)=>{return Diagnostic{phase:255,code:254,at:0};},Ok(s)=>{match flow::analyze(s,64,&grants){
 Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return Diagnostic{phase:0,code:0,at:0};},};},};}
'''


def wide_driver():
    source = states.wide_driver()
    old = 'f.path.count==0'
    require(source.count(old) == 1, 'wide probe changed its path selector')
    source = source.replace(old, 'f.path.count==1 && r::path_at(&data,f.path.start)==u32_at(&raw,12)')
    before = 'match selected{Some(cell)=>{match fact'
    follow = '''match selected{None=>{},Some(root)=>{selected=None;let children=r::cell(&data,root).children;let field=u32_at(&raw,12);i=0;
 while i<children.count{match r::cell(&data,children.start+i).field{Some(f)=>{if f==field{selected=Some(children.start+i);}},None=>{},};i=i+1;}}};
 '''
    require(source.count(before) == 1, 'wide probe changed its cell selector')
    return source.replace(before, follow+before)


def state_case(case):
    return dict(case, expected=case['expected']['state'])


def check_state(case, raw, wide=False):
    if not wide:
        return states.check(state_case(case), raw)
    value = protocol.decode(raw)
    protocol.require_equal(case, value, states.expected_probe(state_case(case)), 'wide_tag_refinement_mismatch')
    return value['value']


def check_flow(case, raw):
    value = protocol.decode(raw)
    protocol.require_equal(case, value, protocol.returned(case['expected']['checked']), 'tagged_flow_boundary_mismatch')
    return value['value']


def negative_controls(case, value, check):
    count = 0
    for path, old in storage.scalar_paths(value):
        bad = copy.deepcopy(value); cursor = bad
        for k in path[:-1]: cursor = cursor[k]
        cursor[path[-1]] = not old if type(old) is bool else old+1
        try: check(case, json.dumps(protocol.returned(bad)))
        except ValueError: count += 1
        else: raise ValueError('tag refinement observation mutation accepted: '+repr(path))
    return count


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', tag_refinements_verified=False, boolean_outcomes_verified=False,
                  capability_tag_edges_verified=False, public_match_semantics_verified=False,
                  cleanup_verified=False, user_codegen_verified=False, cases=[], probes=[], state_mutations=0, flow_mutations=0,
                  protocol_controls=[], reference_decisions=[], owner_controls=[])
    result['manifest_sha256'] = digest(FIXTURES)
    root = recorder.directory/'tagged-refinements'; root.mkdir(); isolated = root/'standalone'; isolated.mkdir()
    def project(name, source):
        folder = root / (name + "-source"); folder.mkdir(); (folder/'main.cappu').write_text(source, encoding='utf8', newline='\n'); manifest = folder/'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n', encoding='utf8'); return manifest
    def build(name, source):
        manifest = project(name, source); target = root/(name+('.exe' if os.name == 'nt' else ''))
        recorder.run([compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD]); copied = isolated/target.name; shutil.copy2(target, copied)
        result.setdefault('emitters', []).append(dict(name=name, c_sha256=digest(target.with_suffix('.c')), binary_sha256=digest(copied)))
        return manifest, copied
    state_manifest, state_native = build('state', states.driver()); flow_manifest, flow_native = build('checked', flow_driver())
    wide_manifest, wide_native = build('wide', wide_driver()); cases, probes = fixtures()
    prepared = []
    for case in cases+probes:
        fuel = str(case.get('fuel', 100000000))
        wide = case in probes; folder = root/case['id']; folder.mkdir(); source = folder/'source.cappu'; source.write_bytes(case['source'].encode())
        packed = folder/'state.bin'; packed.write_bytes(moves.encode(case)); flow_input = folder/'checked.bin'; flow_input.write_bytes(bytes([int(case['host'])])+source.read_bytes())
        prepared.append((case, wide, folder, source, packed, flow_input, fuel))
    state_outputs = {}
    for wide, manifest in ((False, state_manifest), (True, wide_manifest)):
        group = [entry for entry in prepared if entry[1] == wide]
        outputs = vm_queries(recorder, compiler, manifest, isolated,
                              [['--input', packed, '--fuel', fuel] for _, _, _, _, packed, _, fuel in group])
        for (case, _, _, _, _, _, _), raw in zip(group, outputs):
            state_outputs[case['id']] = raw
    flow_outputs = vm_queries(recorder, compiler, flow_manifest, isolated,
                              [['--input', flow_input, '--fuel', fuel] for _, _, _, _, _, flow_input, fuel in prepared])
    for (case, wide, folder, source, packed, flow_input, fuel), flow_vm_raw in zip(prepared, flow_outputs):
        state_n = wide_native if wide else state_native
        outputs = []
        for mode in ('vm', 'native'):
            environment = {**os.environ, 'PATH': ''} if mode == 'native' else None
            out = state_outputs[case['id']] if mode == 'vm' else recorder.run(
                [state_n, '--input', packed, '--fuel', fuel], cwd=isolated, env=environment)
            value = check_state(case, out, wide); outputs.append(protocol.decode(out)); (folder/(mode+'-state.json')).write_text(out, encoding='utf8')
            flow_out = flow_vm_raw if mode == 'vm' else recorder.run(
                [flow_native, '--input', flow_input, '--fuel', fuel], cwd=isolated, env=environment)
            flow_value = check_flow(case, flow_out); (folder/(mode+'-checked.json')).write_text(flow_out, encoding='utf8')
            if mode == 'native':
                checker = lambda c, raw: check_state(c, raw, wide)
                result['state_mutations'] += negative_controls(case, value, checker)
                result['flow_mutations'] += negative_controls(case, flow_value, check_flow)
                for label, raw, check in (('state', out, checker), ('checked', flow_out, check_flow)):
                    for replacement in (False, 0.0):
                        bad = protocol.decode(raw); bad['choices_used'] = replacement
                        try: check(case, json.dumps(bad))
                        except ValueError: result['protocol_controls'].append(case['id']+'-'+label+'-'+repr(replacement))
                        else: raise ValueError('invalid refinement protocol accepted')
        require(protocol.exact(outputs[0], outputs[1]), 'VM/native tag states differ')
        recorder.run([compiler, 'check', source], expected=case['seed_exit'], kind='reference_decision_mismatch')
        result['probes' if wide else 'cases'].append(dict(id=case['id'], status='passed', scope=case['scope'], source_sha256=digest(source), input_sha256=digest(packed), checked_input_sha256=digest(flow_input), output_sha256=digest(folder/'native-state.json'), checked_output_sha256=digest(folder/'native-checked.json')))
        result['reference_decisions'].append(dict(id=case['id'], exit=case['seed_exit'], scope=case['scope']))
    control = project('raw-data-not-moves', 'import compiler::resource_moves as m;import compiler::resource_path_state as r;fn bad(p:r::Data)->m::Moves{return p;}fn main(){}'); target = control.parent/'forbidden.exe'
    for command in ([compiler, 'check', control], [compiler, 'build', control, '-o', target, '--cc', cc, *QUERY_BUILD]):
        out = recorder.run(command, expected=1)
        require('error[E2001]' in out and not target.exists() and not target.with_suffix('.c').exists(), 'condition states forged a source owner')
    result['owner_controls'].append('raw-data-not-moves')
    result.update(status='passed', tag_refinements_verified=True, boolean_outcomes_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True); parser.add_argument('--cc')
    parser.add_argument('--output', type=Path); parser.add_argument('--timeout', type=float, default=600); args = parser.parse_args(argv)
    if args.timeout <= 0: parser.error('--timeout must be positive')
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file(): raise verify.Failure('tool_missing', 'Stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), tagged_refinements={}); accept(ctx.recorder, compiler, ctx.cc, ctx.report['tagged_refinements'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None: os.environ['CC'] = args.cc
        folder = (args.output or ROOT/'build/tagged-refinements'/uuid.uuid4().hex).resolve()
        report = verify.run_gates(folder, args.timeout, gates=(verify.Gate('tagged-refinements', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None: os.environ.pop('CC', None)
        else: os.environ['CC'] = previous
    print('Tag refinements', report['status'], '(not conditional capability edges or user generation)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

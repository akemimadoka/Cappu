"""Union complete resource type graphs, with body and conditional-flow owners closed."""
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
from compiler import verify_resource_model as model
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/model.json'


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    model.require(type(data.get('schema')) is int and data['schema'] == 1
        and data.get('component') == 'variant-resource-model' and data.get('range') == 'C1750-C1799'
        and data.get('reference_sha256') == digest(model.FIXTURES), 'wrong union model reference / scope')
    references = {c['id']: c for c in model.fixtures()}
    rows = data['cases']
    model.require([c['id'] for c in rows] == [f'C{i}' for i in range(1750, 1780)]
        and len({c['name'] for c in rows}) == 30, 'incomplete union model matrix')
    cases = []
    for row in rows:
        case = copy.deepcopy(row)
        expected = copy.deepcopy(references[row['reference']]['expected'])
        for patch in row['changes']:
            model.require(set(patch) == {'path', 'value'} and type(patch['path']) is list,
                          'invalid prior-oracle change')
            path = patch['path']
            if not path:
                expected = copy.deepcopy(patch['value'])
            else:
                target = expected
                for key in path[:-1]:
                    target = target[key]
                model.require(path[-1] in target if type(target) is dict
                              else type(path[-1]) is int and 0 <= path[-1] < len(target),
                              'oracle change addresses a nonexistent field')
                target[path[-1]] = copy.deepcopy(patch['value'])
        case['expected'] = expected
        cases.append(case)
    model.require(sum('data' in c['expected'] for c in cases) == 16, 'union graph acceptance boundary changed')
    return cases


def guard_driver():
    source = '''import compiler::source as text;import compiler::resource_types as signatures;
import compiler::resource_typed as body_types;import compiler::resource_contracts as contracts;import compiler::resource_flow as flow;
type Diagnostic = {phase:u8,code:u8,at:usize};
type Output = {signature:Diagnostic,body:Diagnostic,contract:Diagnostic,checked:Diagnostic};
fn source(bytes:&Vec<u8>)->Option<text::Source>{let mut copy=vec_new::<u8>();let mut i:usize=0;while i<vec_len(bytes){match vec_try_push(&mut copy,vec_get_copy(bytes,i)){Some(_)=>{return None;},None=>{},};i=i+1;}match text::from_bytes(copy){Ok(s)=>{return Some(s);},Err(_)=>{return None;}};}
'''
    for name, call in [('signature', 'signatures::analyze(s)'), ('body', 'body_types::analyze(s,64)'),
                       ('contract', 'contracts::analyze(s,64)'), ('checked', 'flow::analyze(s,64,&grants)')]:
        source += ('fn ' + name + '(bytes:&Vec<u8>)->Diagnostic{let grants=vec_new::<flow::Grant>();'
            'match source(bytes){None=>{return Diagnostic{phase:255,code:255,at:0};},Some(s)=>{match '
            + call + '{Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},'
            'Ok(_)=>{return Diagnostic{phase:0,code:0,at:0};},};},};}\n')
    return source + 'fn main()->Output{let mut raw=vec_new::<u8>();let _=io_read_input(&mut raw);return Output{signature:signature(&raw),body:body(&raw),contract:contract(&raw),checked:checked(&raw)};}'


def expected_guard(case):
    def diagnostic(e):
        return dict(phase=e['phase'], code=e['code'], at=e['byte_offset']) if e else dict(phase=0, code=0, at=0)
    error = diagnostic(case['checked_error'])
    return protocol.returned(dict(signature=diagnostic(case['signature_error']), body=diagnostic(case['expected'].get('error')),
                                  contract=diagnostic(case['expected'].get('error')), checked=copy.deepcopy(error)))


def accept(recorder, compiler, cc, result):
    cases = fixtures()
    model.accept(recorder, compiler, cc, result, cases=cases, directory='variant-model', negative_case='C1752')
    result.update(status='incomplete', mode='actual-cappu-union-resource-model',
                  active_member_semantics_verified=False, user_union_codegen_verified=False,
                  manifest_sha256=digest(FIXTURES), reference_manifest_sha256=digest(model.FIXTURES), guard_cases=[])
    root = recorder.directory / 'variant-model'
    project = root / 'guard'
    project.mkdir()
    (project / 'main.cappu').write_text(guard_driver(), encoding='utf-8', newline='\n')
    manifest = project / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8', newline='\n')
    binary = project / ('guard.exe' if os.name == 'nt' else 'guard')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    standalone = root / 'standalone'
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    result['guard'] = dict(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(copied))
    result['guard_protocol_controls'] = []
    for case in cases:
        source = root / case['id'] / 'input.cappu'
        expected = expected_guard(case)
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            raw = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            actual = protocol.decode(raw)
            protocol.require_equal(case, actual, expected, 'union_checked_owner_boundary')
            (source.parent / (mode + '-guard.json')).write_text(raw, encoding='utf-8', newline='\n')
            if mode == 'native':
                bad = copy.deepcopy(actual)
                bad['value']['body']['phase'] = not bool(bad['value']['body']['phase'])
                try:
                    protocol.require_equal(case, bad, expected, 'bad_union_phase')
                except ValueError:
                    result['guard_protocol_controls'].append(case['id'])
                else:
                    raise ValueError('noninteger owner phase accepted')
        result['guard_cases'].append(dict(id=case['id'], status='passed',
            output_sha256=digest(source.parent / 'native-guard.json')))
    result.update(status='passed', union_complete_type_identities_verified=True)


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
        ctx.report.update(compiler_sha256=digest(compiler), variant_model={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['variant_model'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/variant-model' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout,
            gates=(verify.Gate('variant-model', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Union complete resource models', report['status'], '(not active-member checking)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

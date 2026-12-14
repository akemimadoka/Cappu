"""Explicit ordinary reference body types; no borrowed storage or execution proof."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil

from compiler import verify_scalar_reference as protocol
from compiler import verify_resource_typing as typing
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/body-types.json'


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_body_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-body-types-only', 'wrong body type scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in (*range(4860, 4874), *range(4910, 4919), *range(4960, 4967))], 'missing body type cases')
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
    return cases


def driver(explicit=False):
    source = typing.driver().replace('r::analyze(s,', 'r::analyze_reference_types(s,')
    if explicit:
        source = source.replace('fn main()->Output',
            'fn read(s:text::Source,bits:u8)->result::Result<r::BodyTypes,r::Diagnostic>{'
            'match m::analyze_reference_types(s){Err(e)=>{return result::err::<r::BodyTypes,r::Diagnostic>(r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},'
            'Ok(p)=>{return r::check_reference_types(p,bits);},};}fn main()->Output')
        source = source.replace('r::analyze_reference_types(s,', 'read(s,')
    return 'import compiler::resource_model as m;import std::result as result;' + source


def guard_driver():
    return ('import compiler::resource_typed as t;import compiler::resource_storage as s;import compiler::source as text;'
            'type Output = {phase:u8,code:u8,at:usize};'
            'fn main()->Output{let mut b=vec_new::<u8>();let _=io_read_input(&mut b);'
            'match text::from_bytes(b){Err(_)=>{return Output{phase:255,code:255,at:0};},Ok(source)=>{'
            'match t::analyze_reference_types(source,64){Err(e)=>{return Output{phase:e.phase,code:e.code,at:e.position.byte_offset};},'
            'Ok(body)=>{match s::prepare(body){Err(e)=>{return Output{phase:e.phase,code:e.code,at:e.position.byte_offset};},'
            'Ok(_)=>{return Output{phase:0,code:0,at:0};},};},};},};}')


def check(case, output):
    raw = protocol.decode(output)
    e = case['expected']
    if 'diagnostic' in e:
        d = e['diagnostic']
        value = dict(data={'None': True}, error={'Some': dict(phase=d['phase'], code=d['code'], position=position(case['source'].encode(), d['byte_offset']))})
        require(protocol.exact(raw, protocol.returned(value)), f"{case['id']}: wrong ordinary reference type diagnostic")
        return
    value = raw['value']
    require(protocol.exact({**raw, 'value': None}, protocol.returned(None))
            and set(value) == {'data', 'error'} and protocol.exact(value['error'], {'None': True})
            and set(value['data']) == {'Some'}, 'wrong body type protocol')
    data = typing.expand(value['data']['Some'])
    require(protocol.exact([[n['kind'], n['type_id']] for n in data['nodes']], e['nodes']), f"{case['id']}: wrong resolved node types")
    paths = []
    for p in data['projections']:
        r = p['path']
        require(r['start'] + r['count'] <= len(data['paths']), 'projection path outside owner')
        paths.append(data['paths'][r['start']:r['start'] + r['count']])
    require(protocol.exact(paths, e['paths']), f"{case['id']}: wrong real projection paths")


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', reference_body_types_verified=False, reference_borrowing_verified=False, cases=[])
    root = recorder.directory / 'reference-body'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    programs = {}
    for name, source in [('direct', driver()), ('explicit', driver(True)), ('guard', guard_driver())]:
        folder = root / name
        folder.mkdir()
        (folder / 'main.cappu').write_text(source, encoding='utf-8')
        manifest = folder / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix())
                            + '\nstd=' + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
        binary = folder / ('query.exe' if os.name == 'nt' else 'query')
        recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
        copied = standalone / (name + binary.suffix)
        shutil.copy2(binary, copied)
        programs[name] = (manifest, copied)
    for case in fixtures():
        source = root / (case['id'] + '.cappu')
        source.write_bytes(case['source'].encode())
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        for mode in ('vm', 'native'):
            for name, (manifest, binary) in programs.items():
                if name == 'guard' and ('diagnostic' in case['expected'] or '&' not in case['source']):
                    continue
                command = [compiler, 'run', manifest] if mode == 'vm' else [binary]
                output = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                                      env={**os.environ, 'PATH': ''} if mode == 'native' else None)
                if name == 'guard':
                    require(protocol.exact(protocol.decode(output), protocol.returned(dict(phase=6, code=10, at=case['source'].index('&')))),
                            f"{case['id']}: reference body types upgraded to unchecked Prepared")
                else:
                    check(case, output)
        row['status'] = 'passed'
    from compiler import verify_reference_writes as writes
    result['write_types'] = {}
    writes.accept(recorder, compiler, cc, result['write_types'])
    result.update(status='passed', reference_body_types_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args(argv)

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), reference_body={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_body'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-body', run, tools=('cc',)),), complete_acceptance=False)
    print('reference-body ' + report['status'] + ' (ordinary types only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

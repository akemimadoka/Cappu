"""Check F0 generic definitions (F04 G2) with opaque parameter types against Stage 0; no instantiation or execution."""
import argparse
import json
import os
from pathlib import Path
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_generic_syntax import EXIT, position_of
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/generics/definitions.json'
IDS = [f'G2-{i:02d}' for i in range(1, 25)]
# F0 (phase, code) for each rule a rejected definition exercises, with the
# Stage 0 code of the same rule. The concrete-type analogue of each rule
# reports the same F0 pair, so opaque parameters reuse the existing checks.
RULES = {
    (2, 1): {'E1001'}, (3, 14): {'E2013'}, (5, 1): {'E2005'}, (5, 4): {'E2001', 'E2005'},
    (5, 13): {'E2008'}, (7, 5): {'E2009'}, (7, 8): {'E2009'}, (8, 1): {'E3001'},
    (9, 1): {'E3001'}, (9, 10): {'E0002'}, (9, 14): {'E3005'},
}
# Accepted by Stage 0: planning waits for instantiation (G3b) and the ordinary
# typed entry rejects generic calls until instances are checked (G3b); both
# are the explicit unsupported code.
BOUNDARIES = {(10, 10), (5, 10)}


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('generic_definition_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('scope') == 'f0-generic-definitions', 'wrong generic definition scope')
    cases = data['cases']
    require([c['id'] for c in cases] == IDS, 'missing generic definition cases')
    for c in cases:
        s, f = c['stage0'], c['f0']
        require(set(f) == {'phase', 'code', 'line', 'column'}, f"{c['id']}: wrong F0 expectation shape")
        pair = (f['phase'], f['code'])
        if s['status'] == 'ok':
            require(set(s) == {'status'} and pair in BOUNDARIES, f"{c['id']}: an accepted definition must stop at a boundary")
        else:
            require(set(s) == {'status', 'code', 'line', 'column'} and s['code'] in RULES.get(pair, ()),
                    f"{c['id']}: F0 {pair} does not implement Stage 0 {s['code']}")
    require({c['stage0']['status'] for c in cases} == {'ok', 'rejected'}, 'definitions need accepted and rejected cases')
    return cases


def driver():
    return ('import compiler::resource_plan as plan;import compiler::resource_flow as flow;import compiler::typed as typed;'
            'import compiler::source as text;'
            'type Output={planned:Option<typed::Diagnostic>};'
            'fn main()->Output{let mut b=vec_new::<u8>();if io_read_input(&mut b)!=0{return Output{planned:None};}'
            'let g=vec_new::<flow::Grant>();'
            'match text::from_bytes(b){Err(_)=>{},Ok(s)=>{match plan::analyze_references(s,64,&g){'
            'Err(e)=>{return Output{planned:Some(e)};},Ok(_)=>{},};},};return Output{planned:None};}')


def check(case, output):
    f = case['f0']
    value = dict(planned={'Some': dict(phase=f['phase'], code=f['code'],
                                       position=position_of(case['source'].encode(), f))})
    require(protocol.exact(protocol.decode(output), protocol.returned(value)), f"{case['id']}: wrong F0 generic definition result")


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', generic_definitions_verified=False, cases=[])
    root = recorder.directory / 'generic-definitions'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    folder = root / 'driver'
    folder.mkdir()
    (folder / 'main.cappu').write_text(driver(), encoding='utf-8')
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix())
                        + '\nstd=' + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
    binary = folder / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    checked = []
    for case in fixtures():
        source = root / (case['id'] + '.cappu')
        source.write_bytes(case['source'].encode())
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        s = case['stage0']
        if s['status'] == 'ok':
            recorder.run([compiler, 'check', source], kind='decision_mismatch')
        else:
            out = recorder.run([compiler, 'check', source], expected=EXIT.get(s['code'], 1), kind='decision_mismatch')
            require(f"{source.name}:{s['line']}:{s['column']}: error[{s['code']}]" in out,
                    f"{case['id']}: Stage 0 did not report {s['code']} at {s['line']}:{s['column']}")
        checked.append((case, source, row))
    queries = [['--input', source, '--fuel', '50000000'] for _, source, _ in checked]
    vm = vm_queries(recorder, compiler, manifest, standalone, queries)
    for i, (case, source, row) in enumerate(checked):
        check(case, vm[i])
        check(case, recorder.run([copied, '--input', source, '--fuel', '50000000'], cwd=standalone,
                                 env={**os.environ, 'PATH': ''}))
        row['status'] = 'passed'
    result.update(status='passed', generic_definitions_verified=True, generic_instantiation=False)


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
        ctx.report.update(compiler_sha256=digest(compiler), generic_definitions={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['generic_definitions'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('generic-definitions', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('generic-definitions ' + report['status'] + ' (definition checks only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

"""Check immediate argument protection; no storage, lifetime or execution proof."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position
from compiler.verify_query_batch import vm_queries

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/calls.json'


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_calls_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-call-accesses', 'wrong call access scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in (*range(4920, 4959), *range(4967, 4979), *range(4980, 4991), *range(5000, 5012), *range(5030, 5040), *range(5061, 5071))], 'missing call access cases')
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
    return cases


def driver(explicit=False):
    read = 'return calls::analyze(s,64);'
    if explicit:
        read = ('match paths::analyze(s,64){Err(e)=>{return result::err::<calls::Counts,paths::Diagnostic>(e);},'
                'Ok(p)=>{return calls::check(&p);},};')
    return ('import compiler::reference_calls as calls;import compiler::reference_paths as paths;'
            'import compiler::source as text;import std::result as result;'
            'fn read(s:text::Source)->result::Result<calls::Counts,paths::Diagnostic>{' + read + '}'
            'type Output = {data:Option<calls::Counts>,error:Option<paths::Diagnostic>};'
            'fn main()->Output{let mut b=vec_new::<u8>();if io_read_input(&mut b)==0{'
            'match text::from_bytes(b){Err(_)=>{},Ok(s)=>{match read(s){'
            'Err(e)=>{return Output{data:None,error:Some(e)};},Ok(c)=>{return Output{data:Some(c),error:None};},'
            '};},};}return Output{data:None,error:None};}')


def check(case, output):
    expected = case['expected']
    if 'counts' in expected:
        value = dict(data={'Some': expected['counts']}, error={'None': True})
    else:
        error = dict(phase=6, code=expected['code'], position=position(case['source'].encode(), expected['at']))
        value = dict(data={'None': True}, error={'Some': error})
    require(protocol.exact(protocol.decode(output), protocol.returned(value)),
            f"{case['id']}: wrong call access counts, conflict or location")


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', reference_call_accesses_verified=False, reference_borrowing_verified=False, cases=[])
    root = recorder.directory / 'reference-calls'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    programs = {}
    for name, source in [('direct', driver()), ('explicit', driver(True))]:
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
    prepared = []
    for case in fixtures():
        source = root / (case['id'] + '.cappu')
        source.write_bytes(case['source'].encode())
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        diagnostic = {11: 'E3006', 12: 'E2007'}.get(case['expected'].get('code'))
        prior = recorder.run([compiler, 'check', source], expected=1 if diagnostic else 0, kind='decision_mismatch')
        if diagnostic:
            require(f'error[{diagnostic}]' in prior, f"{case['id']}: missing Stage 0 {diagnostic}")
        prepared.append((case, source, row))
    queries = [['--input', source, '--fuel', '50000000'] for _, source, _ in prepared]
    vm_outputs = {name: vm_queries(recorder, compiler, manifest, standalone, queries)
                  for name, (manifest, _) in programs.items()}
    for i, (case, source, row) in enumerate(prepared):
        for mode in ('vm', 'native'):
            for name, (manifest, binary) in programs.items():
                command = [compiler, 'run', manifest] if mode == 'vm' else [binary]
                output = vm_outputs[name][i] if mode == 'vm' else recorder.run(
                    [*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                    env={**os.environ, 'PATH': ''})
                check(case, output)
        row['status'] = 'passed'
    result.update(status='passed', reference_call_accesses_verified=True)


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
        ctx.report.update(compiler_sha256=digest(compiler), reference_calls={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_calls'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-calls', run, tools=('cc',)),), complete_acceptance=False)
    print('reference-calls ' + report['status'] + ' (call accesses only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

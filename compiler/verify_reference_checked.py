"""Check the reference Contracts -> Checked factory (A4c-R R2); no plan, cleanup or execution proof."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position
from compiler.verify_query_batch import vm_queries

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/checked.json'
REUSED = {name: ROOT / 'compiler/fixtures/references' / name for name in ('execution.json', 'prepared.json')}
IDS = [f'C{i}' for i in (*range(5100, 5114), *range(5171, 5176))]
OPERATIONS = {1, 2, 4}


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_checked_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-checked-static', 'wrong reference checked scope')
    reused = {name: {c['id']: c for c in protocol.decode(path.read_text(encoding='utf-8'))['cases']}
              for name, path in REUSED.items()}
    cases = []
    for c in data['cases']:
        if 'from_fixture' in c:
            source = reused.get(c['from_fixture'], {}).get(c['id'])
            require(source is not None and 'source' in source and 'source' not in c,
                    f"{c['id']}: reused source must come from a frozen reference fixture")
            c = {**c, 'source': source['source'], 'source_sha256': source['source_sha256']}
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
        e = c['expected']
        require(e == {'checked': True} or set(e) == {'phase', 'code', 'at', 'stage0'},
                f"{c['id']}: wrong expectation shape")
        require(all(set(g) == {'function', 'operation'} and g['operation'] in OPERATIONS
                    and 0 <= g['function'] < 256 for g in c['grants']) and len(c['grants']) < 128,
                f"{c['id']}: invalid grants")
        cases.append(c)
    require([c['id'] for c in cases] == IDS, 'missing reference checked cases')
    return cases


def encode(case):
    grants = bytes([len(case['grants'])]) + b''.join(bytes([g['function'], g['operation']]) for g in case['grants'])
    return grants + case['source'].encode()


def driver():
    return ('import compiler::resource_contracts as contracts;import compiler::resource_flow as flow;'
            'import compiler::source as text;'
            'type Output = {checked:bool,references:bool,error:Option<contracts::Diagnostic>,'
            'flow_error:Option<flow::Diagnostic>};'
            'fn none()->Output{return Output{checked:false,references:false,error:None,flow_error:None};}'
            'fn main()->Output{let mut raw=vec_new::<u8>();if io_read_input(&mut raw)!=0||vec_len(&raw)==0{return none();}'
            'let n=vec_get_copy(&raw,0) as usize;if vec_len(&raw)<1+n*2{return none();}'
            'let mut g=vec_new::<flow::Grant>();let mut i=0usize;'
            'while i<n{match vec_try_push(&mut g,flow::Grant{function:vec_get_copy(&raw,1+i*2) as usize,'
            'operation:vec_get_copy(&raw,2+i*2)}){None=>{},Some(_)=>{return none();},};i=i+1;}'
            'let mut b=vec_new::<u8>();i=1+n*2;while i<vec_len(&raw){match vec_try_push(&mut b,vec_get_copy(&raw,i)){'
            'None=>{},Some(_)=>{return none();},};i=i+1;}'
            'match text::from_bytes(b){Err(_)=>{},Ok(s)=>{match contracts::analyze_references(s,64){'
            'Err(e)=>{return Output{checked:false,references:false,error:Some(e),flow_error:None};},'
            'Ok(c)=>{let r=contracts::references(&c);match flow::check(c,&g){'
            'Err(e)=>{return Output{checked:false,references:r,error:None,flow_error:Some(e)};},'
            'Ok(_)=>{return Output{checked:true,references:r,error:None,flow_error:None};},};},};},};return none();}')


def check(case, output):
    e = case['expected']
    if e == {'checked': True}:
        value = dict(checked=True, references=True, error={'None': True}, flow_error={'None': True})
    else:
        d = dict(phase=e['phase'], code=e['code'], position=position(case['source'].encode(), e['at']))
        if e['phase'] <= 7:
            value = dict(checked=False, references=False, error={'Some': d}, flow_error={'None': True})
        else:
            value = dict(checked=False, references=True, error={'None': True}, flow_error={'Some': d})
    require(protocol.exact(protocol.decode(output), protocol.returned(value)),
            f"{case['id']}: wrong reference Checked decision or location")


def stage0_matches(case, output):
    e = case['expected']
    found = re.search(r':(\d+):(\d+): error\[(E\d{4})\]', output)
    want = position(case['source'].encode(), e['at'])
    return (found is not None and found.group(3) == e['stage0']
            and (int(found.group(1)), int(found.group(2))) == (want['line'], want['column']))


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', reference_checked_verified=False, reference_execution_verified=False, cases=[])
    root = recorder.directory / 'reference-checked'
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
    prepared = []
    for case in fixtures():
        source = root / (case['id'] + '.cappu')
        source.write_bytes(case['source'].encode())
        query = root / (case['id'] + '.in')
        query.write_bytes(encode(case))
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        rejected = case['expected'] != {'checked': True}
        exit_code = 0
        if rejected:
            exit_code = 2 if case['expected']['stage0'] == 'E0002' else 1
        prior = recorder.run([compiler, 'check', source], expected=exit_code, kind='decision_mismatch')
        if rejected:
            require(stage0_matches(case, prior), f"{case['id']}: Stage 0 diagnostic or position differs")
        prepared.append((case, query, row))
    queries = [['--input', query, '--fuel', '50000000'] for _, query, _ in prepared]
    vm = vm_queries(recorder, compiler, manifest, standalone, queries)
    for i, (case, query, row) in enumerate(prepared):
        check(case, vm[i])
        check(case, recorder.run([copied, '--input', query, '--fuel', '50000000'], cwd=standalone,
                                 env={**os.environ, 'PATH': ''}))
        row['status'] = 'passed'
    result.update(status='passed', reference_checked_verified=True)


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
        ctx.report.update(compiler_sha256=digest(compiler), reference_checked={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_checked'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-checked', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('reference-checked ' + report['status'] + ' (static decisions only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

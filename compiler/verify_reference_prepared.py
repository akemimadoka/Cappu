"""Check sealed reference storage (A4c-R R1); no contracts, moves, flow or execution proof."""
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
FIXTURES = ROOT / 'compiler/fixtures/references/prepared.json'
EXECUTION = ROOT / 'compiler/fixtures/references/execution.json'
IDS = [f'C{i}' for i in (*range(5100, 5114), 5171, 5172)]
FIELDS = ('referents', 'bases', 'parameter_bases', 'loans', 'writes')


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_prepared_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-prepared-storage', 'wrong prepared storage scope')
    reused = {c['id']: c for c in protocol.decode(EXECUTION.read_text(encoding='utf-8'))['cases']}
    cases = []
    for c in data['cases']:
        if 'from_fixture' in c:
            require(c['from_fixture'] == EXECUTION.name and c['id'] in reused and 'source' not in c,
                    f"{c['id']}: reused source must come from the execution priors")
            prior = reused[c['id']]
            c = {**c, 'source': prior['source'], 'source_sha256': prior['source_sha256'],
                 'stage0_rejected': prior['expected']['status'] == 'rejected'}
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
        e = c['expected']
        require(set(e) == set(FIELDS) or set(e) == {'code', 'at'}, f"{c['id']}: wrong expectation shape")
        cases.append(c)
    require([c['id'] for c in cases] == IDS, 'missing prepared storage cases')
    return cases


def driver():
    return ('import compiler::resource_storage as storage;import compiler::resource_typed as typed;'
            'import compiler::source as text;'
            'type Data = {referents:usize,bases:usize,parameter_bases:usize,loans:usize,writes:usize,'
            'references:bool,ordinary_rejected:bool};'
            'type Output = {data:Option<Data>,error:Option<typed::Diagnostic>};'
            'fn ordinary(s:text::Source)->bool{match storage::analyze(s,64){Err(_)=>{return true;},'
            'Ok(_)=>{return false;},};}'
            'fn main()->Output{let mut b=vec_new::<u8>();if io_read_input(&mut b)==0{let mut c=vec_new::<u8>();'
            'let mut i=0usize;while i<vec_len(&b){match vec_try_push(&mut c,vec_get_copy(&b,i)){None=>{},'
            'Some(_)=>{return Output{data:None,error:None};},};i=i+1;}'
            'match text::from_bytes(b){Err(_)=>{},Ok(s)=>{match storage::analyze_references(s,64){'
            'Err(e)=>{return Output{data:None,error:Some(e)};},'
            'Ok(p)=>{let mut d=Data{referents:0,bases:0,parameter_bases:0,loans:storage::loan_count(&p),'
            'writes:storage::reference_write_count(&p),references:storage::references(&p),ordinary_rejected:false};'
            'i=0;while i<storage::place_count(&p){let q=storage::place_info(&p,i);'
            'if q.kind==6{d.referents=d.referents+1;match q.parent{None=>{d.bases=d.bases+1;'
            'if storage::place_info(&p,q.root).kind==1{d.parameter_bases=d.parameter_bases+1;}},Some(_)=>{},};}'
            'i=i+1;}'
            'match text::from_bytes(c){Err(_)=>{},Ok(o)=>{d.ordinary_rejected=ordinary(o);},};'
            'return Output{data:Some(d),error:None};},};},};}return Output{data:None,error:None};}')


def check(case, output):
    e = case['expected']
    if 'code' in e:
        error = dict(phase=6, code=e['code'], position=position(case['source'].encode(), e['at']))
        value = dict(data={'None': True}, error={'Some': error})
    else:
        value = dict(data={'Some': dict(**{k: e[k] for k in FIELDS}, references=True, ordinary_rejected=True)},
                     error={'None': True})
    require(protocol.exact(protocol.decode(output), protocol.returned(value)),
            f"{case['id']}: wrong sealed reference storage")


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', reference_prepared_storage_verified=False, cases=[])
    root = recorder.directory / 'reference-prepared'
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
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        rejected = case.get('stage0_rejected', False)
        require(rejected or 'code' not in case['expected'], f"{case['id']}: storage rejection needs a Stage 0 rejection")
        prior = recorder.run([compiler, 'check', source], expected=1 if rejected else 0, kind='decision_mismatch')
        if 'code' in case['expected']:
            require('error[E2007]' in prior, f"{case['id']}: missing Stage 0 E2007")
        prepared.append((case, source, row))
    queries = [['--input', source, '--fuel', '50000000'] for _, source, _ in prepared]
    vm = vm_queries(recorder, compiler, manifest, standalone, queries)
    for i, (case, source, row) in enumerate(prepared):
        check(case, vm[i])
        check(case, recorder.run([copied, '--input', source, '--fuel', '50000000'], cwd=standalone,
                                 env={**os.environ, 'PATH': ''}))
        row['status'] = 'passed'
    result.update(status='passed', reference_prepared_storage_verified=True, reference_checked=False)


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
        ctx.report.update(compiler_sha256=digest(compiler), reference_prepared={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_prepared'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-prepared', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('reference-prepared ' + report['status'] + ' (storage only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

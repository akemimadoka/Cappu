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
LOANS = ROOT / 'compiler/fixtures/references/loans.json'
WRITES = ROOT / 'compiler/fixtures/references/writes.json'
WRITE_TYPES = ROOT / 'compiler/fixtures/references/write-types.json'
ROWS = 6
WRITE_ROWS = 4


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_calls_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-call-accesses', 'wrong call access scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in (*range(4920, 4959), *range(4967, 4979), *range(4980, 4991), *range(5000, 5012), *range(5030, 5040), *range(5061, 5071), *range(5156, 5171))], 'missing call access cases')
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
    return cases


def pinned_loans(cases):
    data = protocol.decode(LOANS.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-call-loans', 'wrong call loan scope')
    accepted = {c['id'] for c in cases if 'counts' in c['expected']}
    pinned = {}
    for c in data['cases']:
        require(c['id'] in accepted and c['id'] not in pinned and 0 < len(c['loans']) <= ROWS,
                f"{c['id']}: pinned loans need one accepted call fixture and at most {ROWS} rows")
        pinned[c['id']] = c['loans']
    return pinned


def write_cases():
    data = protocol.decode(WRITES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-statement-writes', 'wrong statement write scope')
    reused = {c['id']: c for c in protocol.decode(WRITE_TYPES.read_text(encoding='utf-8'))['cases']}
    cases = []
    for c in data['cases']:
        require(len(c['writes']) <= WRITE_ROWS, f"{c['id']}: more than {WRITE_ROWS} pinned writes")
        if 'from_fixture' in c:
            require(c['from_fixture'] == WRITE_TYPES.name and c['id'] in reused and 'source' not in c,
                    f"{c['id']}: writes must reuse an accepted write type fixture")
            source = reused[c['id']]['source']
        else:
            source = c['source']
            require(hashlib.sha256(source.encode()).hexdigest() == c['source_sha256'], f"{c['id']}: frozen source changed")
        cases.append(dict(id=c['id'], source=source, writes=c['writes']))
    require([c['id'] for c in cases] == sorted((c['id'] for c in cases), key=lambda i: int(i[1:])), 'unsorted write cases')
    return cases


def write_rows(source, writes):
    rows = {f'w{i}': {'None': True} for i in range(WRITE_ROWS)}
    for i, w in enumerate(writes):
        rows[f'w{i}'] = {'Some': dict(target=position(source, w['target']), value=position(source, w['value']),
                                      function=w['function'], root=w['root'], depth=w['depth'])}
    return dict(writes=len(writes), **rows)


def check_writes(case, output):
    value = protocol.decode(output)
    require(protocol.exact(value.get('value', {}).get('error'), {'None': True}), f"{case['id']}: write query failed")
    data = value['value']['data'].get('Some')
    want = write_rows(case['source'].encode(), case['writes'])
    require(isinstance(data, dict) and all(protocol.exact(data.get(k), v) for k, v in want.items()),
            f"{case['id']}: wrong reference writes")


def loans_driver():
    rows = ''.join(f'r{i}:Option<Row>,' for i in range(ROWS)) + 'writes:usize,' + ''.join(
        f'w{i}:Option<Written>,' for i in range(WRITE_ROWS))
    fill = ''.join(f'r{i}:row(&p,&a,{i}),' for i in range(ROWS)) + 'writes:calls::write_count(&a),' + ''.join(
        f'w{i}:written(&p,&a,{i}),' for i in range(WRITE_ROWS))
    return ('import compiler::reference_calls as calls;import compiler::reference_paths as paths;'
            'import compiler::source as text;'
            'type Row = {call:text::Position,at:text::Position,argument:usize,function:usize,local:bool,root:usize,'
            'depth:usize,exclusive:bool};'
            'type Written = {target:text::Position,value:text::Position,function:usize,root:usize,depth:usize};'
            'type Data = {counts:calls::Counts,loans:usize,' + rows + '};'
            'type Output = {data:Option<Data>,error:Option<paths::Diagnostic>};'
            'fn row(p:&paths::Paths,a:&calls::Accesses,i:usize)->Option<Row>{if i>=calls::loan_count(a){return None;}'
            'let l=calls::loan(a,i);let q=paths::place(p,l.place);'
            'return Some(Row{call:paths::position(p,paths::body_node(p,l.call).start),'
            'at:paths::position(p,paths::body_node(p,l.value).start),argument:l.argument,function:q.function,'
            'local:q.local,root:q.root,depth:q.path.count,exclusive:l.exclusive});}'
            'fn written(p:&paths::Paths,a:&calls::Accesses,i:usize)->Option<Written>{'
            'if i>=calls::write_count(a){return None;}let w=calls::write(a,i);let q=paths::place(p,w.place);'
            'return Some(Written{target:paths::position(p,paths::body_node(p,w.target).start),'
            'value:paths::position(p,paths::body_node(p,w.value).start),function:q.function,root:q.root,'
            'depth:q.path.count});}'
            'fn main()->Output{let mut b=vec_new::<u8>();if io_read_input(&mut b)==0{'
            'match text::from_bytes(b){Err(_)=>{},Ok(s)=>{match paths::analyze(s,64){'
            'Err(e)=>{return Output{data:None,error:Some(e)};},'
            'Ok(p)=>{match calls::accesses(&p){Err(e)=>{return Output{data:None,error:Some(e)};},'
            'Ok(a)=>{return Output{data:Some(Data{counts:calls::counts(&a),loans:calls::loan_count(&a),' + fill
            + '}),error:None};},};},};},};}return Output{data:None,error:None};}')


def check_loans(case, output, pinned):
    expected = case['expected']
    if 'counts' not in expected:
        error = dict(phase=6, code=expected['code'], position=position(case['source'].encode(), expected['at']))
        require(protocol.exact(protocol.decode(output), protocol.returned(dict(data={'None': True}, error={'Some': error}))),
                f"{case['id']}: loan query must report the call access diagnostic")
        return
    value = protocol.decode(output)
    require(protocol.exact(value.get('value', {}).get('error'), {'None': True}), f"{case['id']}: loan query failed")
    data = value['value']['data'].get('Some')
    counts = expected['counts']
    require(isinstance(data, dict) and protocol.exact(data.get('counts'), counts)
            and data.get('loans') == counts['shared'] + counts['exclusive'],
            f"{case['id']}: loans differ from the shared and exclusive argument counts")
    require(all(protocol.exact(data.get(k), v) for k, v in write_rows(b'', []).items()),
            f"{case['id']}: call fixtures write through no reference")
    rows = pinned.get(case['id'])
    if rows is None:
        return
    source = case['source'].encode()
    want = {**write_rows(source, []), **{f'r{i}': {'None': True} for i in range(ROWS)},
            **{f'r{i}': {'Some': dict(call=position(source, r['call']), at=position(source, r['at']),
                                      argument=r['argument'], function=r['function'], local=r['local'],
                                      root=r['root'], depth=r['depth'], exclusive=r['exclusive'])}
               for i, r in enumerate(rows)}}
    require(protocol.exact(protocol.decode(output),
                           protocol.returned(dict(data={'Some': dict(counts=counts, loans=len(rows), **want)},
                                                  error={'None': True}))),
            f"{case['id']}: wrong pinned loans")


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
    result.update(status='incomplete', reference_call_accesses_verified=False, reference_call_loans_verified=False,
                  reference_borrowing_verified=False, cases=[])
    root = recorder.directory / 'reference-calls'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    programs = {}
    for name, source in [('direct', driver()), ('explicit', driver(True)), ('loans', loans_driver())]:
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
    cases = fixtures()
    pinned = pinned_loans(cases)
    for case in cases:
        source = root / (case['id'] + '.cappu')
        source.write_bytes(case['source'].encode())
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        diagnostic = {11: 'E3006', 12: 'E2007', 13: 'E3001'}.get(case['expected'].get('code'))
        prior = recorder.run([compiler, 'check', source], expected=1 if diagnostic else 0, kind='decision_mismatch')
        if diagnostic:
            require(f'error[{diagnostic}]' in prior, f"{case['id']}: missing Stage 0 {diagnostic}")
            if diagnostic == 'E3006':
                pos = position(case['source'].encode(), case['expected']['at'])
                require(f":{pos['line']}:{pos['column']}: error[E3006]" in prior.splitlines()[0],
                        f"{case['id']}: Stage 0 conflict location changed")
        prepared.append((case, source, row))
    writes = []
    for case in write_cases():
        source = root / (case['id'] + '-writes.cappu')
        source.write_bytes(case['source'].encode())
        row = dict(id=case['id'], kind='writes', status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        recorder.run([compiler, 'check', source], expected=0, kind='decision_mismatch')
        writes.append((case, source, row))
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
                (check_loans(case, output, pinned) if name == 'loans' else check(case, output))
        row['status'] = 'passed'
    manifest, binary = programs['loans']
    vm = vm_queries(recorder, compiler, manifest, standalone, [['--input', source, '--fuel', '50000000']
                                                                for _, source, _ in writes])
    for i, (case, source, row) in enumerate(writes):
        check_writes(case, vm[i])
        check_writes(case, recorder.run([binary, '--input', source, '--fuel', '50000000'], cwd=standalone,
                                        env={**os.environ, 'PATH': ''}))
        row['status'] = 'passed'
    result.update(status='passed', reference_call_accesses_verified=True, reference_call_loans_verified=True,
                  reference_writes_listed=True, pinned_loan_cases=len(pinned), write_cases=len(writes))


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

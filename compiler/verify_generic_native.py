"""Execute F0-generated C for generic programs (G3b, nested calls G3c) against frozen Stage 0 run output and diagnostics."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil

from compiler import verify_generic_combinations as combinations
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import digest, position

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/generics/native.json'
DRIVER = ROOT / 'compiler/resource-driver/cappu.toml'
OPERATIONS = dict(issue=1, consume=2, observe=4)
EMITTER_EXITS = (0, 11, 12, 13, 14, 15, 16)
HEADER = 321
VM = ('GN-01', 'GN-09', 'GN-43', 'GN-50', 'GN-55', 'GN-57', 'GN-63', 'GN-68')
DIAGNOSTIC = re.compile(r':(\d+):(\d+): error\[(E\d+)\]')


def require(ok, message, kind='generic_native_mismatch'):
    if not ok:
        raise protocol.ReferenceFailure(kind, message)


def function_names(source):
    """Function IDs as the emitter's grants count them: every `fn`, generic definitions included."""
    return re.findall(r'\bfn\s+([A-Za-z_]\w*)', source)


def validate(doc, scope='f0-generic-native', prefix='GN'):
    require(doc.get('schema') == 1 and doc.get('scope') == scope, f'unknown {scope} fixture')
    cases = doc['cases']
    require([c['id'] for c in cases] == [f'{prefix}-{i:02d}' for i in range(1, len(cases) + 1)], 'case IDs out of order')
    for c in cases:
        names = function_names(c['source'])
        grants = [dict(function=names.index(n), operation=OPERATIONS[o]) for n, o in c['bindings'].items()]
        require(c['grants'] == grants, f"{c['id']}: grants do not follow the bindings")
        e = c['expected']
        if e['status'] == 'ok':
            require(set(e) == {'status', 'exit', 'output'} and e['output']['status'] in ('returned', 'trapped'),
                    f"{c['id']}: incomplete run prior")
        elif e['status'] == 'trapped':
            require(set(e) == {'status', 'code', 'line', 'column'}, f"{c['id']}: incomplete trap prior")
        elif e['status'] == 'unsupported':
            # Stage 0 accepts the program; F0 refuses it at a documented boundary.
            require(set(e) == {'status', 'f0'} and set(e['f0']) == {'stage', 'code', 'line', 'column'}
                    and e['f0']['code'] == 10, f"{c['id']}: incomplete boundary prior")
        else:
            require(e['status'] == 'rejected' and set(e.get('stage0', ())) == {'code', 'line', 'column'}
                    and set(e['f0']) == {'stage', 'code', 'line', 'column'}, f"{c['id']}: incomplete rejection prior")
    require(any(c['expected']['status'] == 'ok' for c in cases)
            and any(c['expected']['status'] == 'rejected' for c in cases), 'outcome matrix incomplete')
    return cases


def check_combinations(cases, priors):
    # Keep the G4 sources and expected results independent of the F0 diagnostics.
    covered = [c for c in cases if 'combination' in c]
    require(sorted(c['combination'] for c in covered) == [f'GC-{i:02d}' for i in range(5, 13)],
            'missing or repeated G4 combination')
    by_id = {prior['id']: prior for prior in priors}
    for case in covered:
        prior = by_id[case['combination']]
        expected = case['expected']
        outcome = (expected['output'] if expected['status'] == 'ok' else
                   dict(status='rejected', code=expected['stage0']['code']))
        require(case['source'] == prior['source'] and case['bindings'] == prior['bindings']
                and protocol.exact(outcome, prior['expected']),
                f"{case['id']}: changed G4 prior {prior['id']}")


def fixtures():
    cases = validate(json.loads(FIXTURES.read_text(encoding='utf-8')))
    check_combinations(cases, combinations.fixtures())
    return cases


def encode(case):
    header = bytearray([len(case['grants'])])
    for g in case['grants']:
        header += g['function'].to_bytes(4, 'little') + bytes([g['operation']])
    require(len(header) <= HEADER, f"{case['id']}: too many grants")
    return bytes(header) + bytes(HEADER - len(header)) + case['source'].encode()


def outcome(text):
    value = protocol.decode(text)
    require(type(value) is dict and value.get('status') == 'returned', f'emitter did not return: {text}')
    return value['value']


def refusal(case):
    f0 = case['expected']['f0']
    source = case['source'].encode()
    lines = source.split(b'\n')
    offset = sum(len(line) + 1 for line in lines[:f0['line'] - 1]) + f0['column'] - 1
    at = position(source, offset)
    require((at['line'], at['column']) == (f0['line'], f0['column']), f"{case['id']}: refusal outside source")
    return dict(stage=f0['stage'], code=f0['code'], position={'Some': at})


def check_trap(cid, text, expected):
    found = DIAGNOSTIC.search(text)
    require(found is not None and (found.group(3), int(found.group(1)), int(found.group(2)))
            == (expected['code'], expected['line'], expected['column']), f'{cid}: wrong trap: {text}')


def accept(recorder, compiler, cc, result):
    run_cases(recorder, compiler, cc, result, fixtures(), 'generic-native', VM, 'generic_native_verified')


def run_cases(recorder, compiler, cc, result, cases, name, vm, verified):
    """Compare Stage 0 and the F0 emitter on each case; accepted cases run natively against Stage 0's output."""
    result.update(status='incomplete', cases=[])
    result[verified] = False
    root = recorder.directory / name
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    suffix = '.exe' if os.name == 'nt' else ''
    emitter = root / ('emitter' + suffix)
    recorder.run([compiler, 'build', DRIVER, '-o', emitter, '--cc', cc], kind='native_build_failure')
    copied = standalone / emitter.name
    shutil.copy2(emitter, copied)
    empty_path = {**os.environ, 'PATH': ''}
    for case in cases:
        cid = case['id']
        work = root / cid
        work.mkdir()
        source = work / 'input.cappu'
        source.write_bytes(case['source'].encode())
        payload = work / 'input.bin'
        payload.write_bytes(encode(case))
        row = dict(id=cid, status='incomplete', input_sha256=digest(payload))
        result['cases'].append(row)
        expected = case['expected']
        rejected = expected['status'] == 'rejected'
        refused = rejected or expected['status'] == 'unsupported'
        # Unsupported syntax has a distinct Stage 0 exit from semantic errors.
        check_exit = 0
        if rejected:
            check_exit = 2 if expected['stage0']['code'] == 'E0002' else 1
        text = recorder.run([compiler, 'check', source], expected=check_exit)
        if rejected:
            found = DIAGNOSTIC.search(text)
            s0 = expected['stage0']
            require(found is not None and (int(found.group(1)), int(found.group(2)), found.group(3))
                    == (s0['line'], s0['column'], s0['code']), f'{cid}: Stage 0 diagnostic changed: {text}')
        flags = [a for n, op in case['bindings'].items() for a in ('--bind', n + '=' + op)]
        if 'combination' in case:
            row['combination'] = case['combination']
            if not rejected:
                actual = recorder.run([compiler, 'run', source, *flags], separate_stderr=True)
                protocol.require_equal(case, protocol.decode(actual), expected['output'], 'vm_mismatch')
        if expected['status'] == 'trapped':
            check_trap(cid, recorder.run([compiler, 'run', source, *flags], expected=3), expected)
        modes = ('vm', 'native') if cid in vm or 'combination' in case else ('native',)
        outcomes, targets = [], []
        for mode in modes:
            target = work / (mode + '.c')
            command = [compiler, 'run', DRIVER] if mode == 'vm' else [copied]
            text = recorder.run([*command, '--input', payload, '--output', target, '--fuel', '500000000'],
                                expected=EMITTER_EXITS, cwd=standalone, env=empty_path if mode == 'native' else None)
            outcomes.append(outcome(text))
            targets.append(target)
        require(all(protocol.exact(o, outcomes[0]) for o in outcomes), f'{cid}: VM/native emitter outcomes differ')
        if refused:
            require(protocol.exact(outcomes[0], refusal(case)), f'{cid}: wrong refusal {outcomes[0]}')
            require(not any(t.exists() for t in targets), f'{cid}: refused program wrote C')
            row['status'] = expected['status']
            continue
        require(outcomes[0]['stage'] == 0, f'{cid}: emitter failed: {outcomes[0]}')
        require(all(t.read_bytes() == targets[0].read_bytes() for t in targets), f'{cid}: VM/native generated C differs')
        binary = work / ('program' + suffix)
        recorder.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', targets[-1], '-o', binary],
                     kind='generated_c_build_failure')
        program = standalone / (cid + suffix)
        shutil.copy2(binary, program)
        if expected['status'] == 'trapped':
            check_trap(cid, recorder.run([program], expected=3, cwd=standalone, env=empty_path,
                                         kind='generated_execution_failure'), expected)
            row.update(status='passed', c_sha256=digest(targets[-1]), binary_sha256=digest(program))
            continue
        stdout = recorder.run([program], expected=expected['exit'], cwd=standalone, env=empty_path,
                              separate_stderr=True, kind='generated_execution_failure')
        require(protocol.exact(protocol.decode(stdout), expected['output']), f'{cid}: native output differs: {stdout}')
        row.update(status='passed', c_sha256=digest(targets[-1]), binary_sha256=digest(program))
    result[verified] = True
    result['status'] = 'passed'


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
        ctx.report.update(compiler_sha256=digest(compiler), generic_native={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['generic_native'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('generic-native', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('generic-native ' + report['status'])
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

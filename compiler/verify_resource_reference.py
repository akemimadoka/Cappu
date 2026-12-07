"""Preflight frozen A4b suites with stage 0; never claim F0 verification."""

import argparse
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as scalar
from compiler.verify_lexer import digest, position

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/cases.json'
FLOW_FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/flow.json'
EXECUTION_FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/execution.json'
SUITES = {
    'seed': (FIXTURES, list(range(572, 596)), {'returned': 12, 'rejected': 10, 'trapped': 2}),
    'flow': (FLOW_FIXTURES, list(range(708, 724)), {'returned': 8, 'rejected': 8, 'trapped': 0}),
    'execution': (EXECUTION_FIXTURES, list(range(900, 916)), {'returned': 11, 'rejected': 3, 'trapped': 2}),
}
HOST_BINDINGS = dict(issue='issue', issue_b='issue', strip='consume', release='consume',
                     clear='consume', shell='consume', observe='observe')


def require(condition, message):
    if not condition:
        raise scalar.ReferenceFailure('reference_mismatch', message)


def fixtures(suite='seed'):
    path, ids, outcomes = SUITES[suite]
    data = scalar.decode(path.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'resource-cleanup'
            and data.get('implementation_status') == 'planned', 'invalid planned A4b manifest')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in ids], 'missing A4b case')
    require(len({c['name'] for c in cases}) == len(cases), 'duplicate A4b name')
    counts = {'returned': 0, 'rejected': 0, 'trapped': 0}
    for case in cases:
        e = case['expected']
        require(type(case['target_bits']) is int and case['target_bits'] == 64, 'A4b requires 64 bits')
        require(type(case['source']) is str and bool(case['source']), 'missing A4b source')
        require(all(type(v) is int and v >= 0 for v in case['events']), 'invalid event oracle')
        require(all(k in HOST_BINDINGS and v == HOST_BINDINGS[k]
                    for k, v in case['bindings'].items()), 'invalid host binding')
        require(e['status'] in counts, 'invalid outcome')
        counts[e['status']] += 1
        if e['status'] == 'returned':
            require(set(e) == {'status', 'value', 'issued', 'consumed', 'capabilities_consumed', 'choices_used'},
                    'incomplete identity oracle')
            require(type(e['choices_used']) is int and e['choices_used'] == 0, 'unexpected choice oracle')
        elif e['status'] == 'rejected':
            require(set(e) == {'status', 'code'} and e['code'] in {'E2001', 'E3001', 'E3002', 'E3003', 'E3004', 'E3012', 'E2014'}
                    and not case['events'], 'invalid rejection oracle')
        else:
            require(set(e) == {'status', 'code', 'byte_offset'} and e['code'] == 'E4010'
                    and type(e['byte_offset']) is int
                    and 0 <= e['byte_offset'] < len(case['source'].encode('utf-8')), 'invalid Trap oracle')
    require(counts == outcomes, 'incomplete A4b coverage')
    return cases


def check(case, stdout, stderr):
    events, diagnostics = [], []
    for line in stderr.splitlines():
        event = re.fullmatch(r'observe\[([0-9]+)\]', line)
        if event:
            require(not diagnostics, f"{case['id']}: event after a diagnostic")
            events.append(int(event[1]))
        else:
            diagnostics.append(line)
    scalar.require_equal(case, events, case['events'], 'event_mismatch')
    e = case['expected']
    if e['status'] == 'returned':
        require(not diagnostics, f"{case['id']}: unexpected stderr")
        scalar.require_equal(case, scalar.decode(stdout), e, 'identity_mismatch')
    else:
        require(not stdout.strip(), f"{case['id']}: failure produced a value")
        error = '\n'.join(diagnostics)
        require(re.findall(r'error\[(E[0-9]+)\]', error) == [e['code']], f"{case['id']}: wrong diagnostic")
        if e['status'] == 'trapped':
            scalar.check_diagnostic(case, error, {**position(case['source'].encode('utf-8'), e['byte_offset']), 'code': e['code']})


def run_checked(recorder, case, command, *, expected, **kwargs):
    stdout = recorder.run(command, expected=expected, separate_stderr=True, **kwargs)
    stderr = (recorder.directory / recorder.commands[-1]['stderr_log']).read_text(encoding='utf-8')
    check(case, stdout, stderr)


def accept(recorder, compiler, cc, result, suite='seed'):
    result.update(mode='seed-only', suite=suite, status='incomplete', f0_resource_verified=False, cases=[])
    root = recorder.directory / 'resource-reference'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    suffix = '.exe' if os.name == 'nt' else ''
    for case in fixtures(suite):
        folder = root / case['id']
        folder.mkdir()
        source = folder / 'input.cappu'
        source.write_bytes(case['source'].encode('utf-8'))
        row = dict(id=case['id'], status='incomplete', directory=folder.relative_to(recorder.directory).as_posix(),
                   source_sha256=digest(source))
        result['cases'].append(row)
        target = folder / ('program' + suffix)
        bindings = [arg for name, op in case['bindings'].items() for arg in ('--bind', name + '=' + op)]
        if case['expected']['status'] == 'rejected':
            for command in ([compiler, 'check', source], [compiler, 'build', source, '-o', target, '--cc', cc, *bindings]):
                run_checked(recorder, case, command, expected=1)
            require(not target.exists() and not target.with_suffix('.c').exists(), 'rejected source produced artifacts')
        else:
            exit_code = 0 if case['expected']['status'] == 'returned' else 3
            run_checked(recorder, case, [compiler, 'run', source, *bindings], expected=exit_code)
            recorder.run([compiler, 'build', source, '-o', target, '--cc', cc, *bindings], kind='native_build_failure')
            binary = standalone / (case['id'] + suffix)
            shutil.copy2(target, binary)
            run_checked(recorder, case, [binary], expected=exit_code, cwd=standalone,
                        env={**os.environ, 'PATH': ''}, kind='native_execution_failure')
            row.update(binary=binary.relative_to(recorder.directory).as_posix(), binary_sha256=digest(binary),
                       c_sha256=digest(target.with_suffix('.c')))
        row['status'] = 'passed'
    result['status'] = 'passed'


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', required=True, type=Path)
    parser.add_argument('--cc')
    parser.add_argument('--suite', choices=tuple(SUITES), default='seed')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'stage 0 executable missing', incomplete=True)
        if struct.calcsize('P') != 8:
            raise verify.Failure('unsupported_target', 'requires 64-bit host', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), resource_manifest_sha256=digest(SUITES[args.suite][0]), resource_reference={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['resource_reference'], args.suite)

    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/resource-reference' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout,
                                 gates=(verify.Gate('resource-reference', run, tools=('cc',)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f'verification[incomplete]: {error}', file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"Resource reference {report['status']} (seed-only, scoped): {directory / 'report.json'}", flush=True)
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

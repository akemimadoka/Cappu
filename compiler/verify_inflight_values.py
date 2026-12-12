"""Frozen in-flight operand lifetime priors; Stage 0 reference only, not F0."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct

from compiler import verify_resource_reference as reference
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import digest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/variants/inflight-values.json'
COUNTS = {'returned': 11, 'trapped': 4, 'rejected': 1, 'unsupported': 1}


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('inflight_reference_mismatch', message)


def validate(data):
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'inflight-values'
            and data.get('scope') == 'stage0-reference-only'
            and data.get('range') == 'C4700-C4799', 'wrong in-flight reference scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(4700, 4717)], 'missing in-flight cases')
    require(len({c['name'] for c in cases}) == len(cases), 'duplicate case name')
    counts = dict.fromkeys(COUNTS, 0)
    for c in cases:
        require(type(c['source']) is str and c['source'], 'missing source')
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
        require(c['bindings'] == {'observe': 'observe', 'issue': 'issue', 'release': 'consume'}, 'unexpected host bindings')
        require(type(c['events']) is list and all(type(x) is int and x >= 0 for x in c['events']), 'invalid event prior')
        e = c['expected']
        require(e['status'] in COUNTS, 'unknown outcome')
        counts[e['status']] += 1
        if e['status'] == 'returned':
            require(set(e) == {'status', 'value', 'issued', 'consumed', 'capabilities_consumed', 'choices_used'}, 'incomplete returned prior')
            require(type(e['value']) is int and type(e['choices_used']) is int and e['choices_used'] == 0, 'invalid return or choice prior')
            ledger = [[], [], []]
            if c['id'] == 'C4706':
                ledger = [[{'id': 0, 'type': 'Ticket', 'capabilities': ['Live']}], [0], [{'resource': 0, 'capability': 'Live'}]]
            require(protocol.exact([e['issued'], e['consumed'], e['capabilities_consumed']], ledger), 'invalid identity or capability prior')
        elif e['status'] == 'trapped':
            require(set(e) == {'status', 'code', 'byte_offset'} and e['code'] == 'E4010'
                    and type(e['byte_offset']) is int and 0 <= e['byte_offset'] < len(c['source'].encode()), 'invalid Trap prior')
        else:
            require(not c['events'] and set(e) == {'status', 'code', 'byte_offset'}
                    and e['code'] == ('E3002' if e['status'] == 'rejected' else 'E0002')
                    and type(e['byte_offset']) is int and 0 <= e['byte_offset'] < len(c['source'].encode()), 'invalid static prior')
    require(counts == COUNTS, 'incomplete outcome matrix')
    return cases


def fixtures():
    return validate(protocol.decode(FIXTURES.read_text(encoding='utf-8')))


def check(case, stdout, stderr):
    reference.check(case, stdout, stderr)
    e = case['expected']
    if e['status'] in ('rejected', 'unsupported'):
        protocol.check_diagnostic(case, stderr, {**reference.position(case['source'].encode(), e['byte_offset']), 'code': e['code']})


def run_checked(recorder, case, command, *, expected, **kwargs):
    stdout = recorder.run(command, expected=expected, separate_stderr=True, **kwargs)
    stderr = (recorder.directory / recorder.commands[-1]['stderr_log']).read_text(encoding='utf-8')
    check(case, stdout, stderr)


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', mode='reference-only', f0_inflight_verified=False,
                  native_reference_programs_verified=False, cases=[])
    require(struct.calcsize('P') == 8, '64-bit reference host required')
    root = recorder.directory / 'inflight-values'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    suffix = '.exe' if os.name == 'nt' else ''
    for case in fixtures():
        folder = root / case['id']
        folder.mkdir()
        source = folder / 'input.cappu'
        source.write_bytes(case['source'].encode())
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        binary = folder / ('program' + suffix)
        bindings = [a for n, op in case['bindings'].items() for a in ('--bind', n + '=' + op)]
        status = case['expected']['status']
        if status in ('rejected', 'unsupported'):
            for command in ([compiler, 'check', source], [compiler, 'build', source, '-o', binary, '--cc', cc, *bindings]):
                run_checked(recorder, case, command, expected=(1, 2))
            require(not binary.exists() and not binary.with_suffix('.c').exists(), 'static rejection emitted artifacts')
        else:
            code = 3 if status == 'trapped' else 0
            run_checked(recorder, case, [compiler, 'run', source, *bindings], expected=code)
            recorder.run([compiler, 'build', source, '-o', binary, '--cc', cc, *bindings], kind='native_build_failure')
            copied = standalone / (case['id'] + suffix)
            shutil.copy2(binary, copied)
            run_checked(recorder, case, [copied], expected=code, cwd=standalone, env={**os.environ, 'PATH': ''})
        row['status'] = 'passed'
    result.update(status='passed', native_reference_programs_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        if struct.calcsize('P') != 8:
            raise verify.Failure('unsupported_target', '64-bit reference host required', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), inflight_reference={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['inflight_reference'])

    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('inflight-reference', run, tools=('cc',)),), complete_acceptance=False)
    print('inflight-reference ' + report['status'] + ' (reference only; F0 not verified)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

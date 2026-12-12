"""Frozen call-period shared/exclusive reference priors; Stage 0 reference only, not F0."""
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
FIXTURES = ROOT / 'compiler/fixtures/references/call-period.json'
COUNTS = {'returned': 8, 'rejected': 7}


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_values_mismatch', message)


def validate(data):
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'call-period-references'
            and data.get('scope') == 'stage0-reference-only'
            and data.get('range') == 'C4800-C4899', 'wrong call-period reference scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(4800, 4815)], 'missing reference cases')
    require(len({c['name'] for c in cases}) == len(cases), 'duplicate case name')
    counts = dict.fromkeys(COUNTS, 0)
    for c in cases:
        require(type(c['source']) is str and c['source'], 'missing source')
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
        require(c['bindings'] == {k: v for k, v in reference.HOST_BINDINGS.items() if 'extern fn ' + k + '(' in c['source']}, 'unexpected host bindings')
        require(type(c['events']) is list and all(type(x) is int and x >= 0 for x in c['events']), 'invalid event prior')
        e = c['expected']
        require(e['status'] in COUNTS, 'unknown outcome')
        counts[e['status']] += 1
        if e['status'] == 'returned':
            require(set(e) == {'status', 'value', 'issued', 'consumed', 'capabilities_consumed', 'choices_used'}, 'incomplete returned prior')
            require(type(e['value']) is int and type(e['choices_used']) is int and e['choices_used'] == 0, 'invalid return or choice prior')
            caps = {'C4805': ['A'], 'C4807': ['A', 'B']}.get(c['id'], [])
            ledger = [[], [], []] if not caps else [[{'id': 0, 'type': 'Ticket', 'capabilities': caps}], [0], [{'resource': 0, 'capability': cap} for cap in caps]]
            require(protocol.exact([e['issued'], e['consumed'], e['capabilities_consumed']], ledger), 'invalid identity or capability prior')
        else:
            codes = {'C4808': 'E3006', 'C4809': 'E3006', 'C4810': 'E3006', 'C4811': 'E3006', 'C4812': 'E2007', 'C4813': 'E2001', 'C4814': 'E3002'}
            require(not c['events'] and set(e) == {'status', 'code'} and e['code'] == codes.get(c['id']), 'invalid static prior')
    require(counts == COUNTS, 'incomplete outcome matrix')
    return cases


def fixtures():
    return validate(protocol.decode(FIXTURES.read_text(encoding='utf-8')))


def check(case, stdout, stderr):
    reference.check(case, stdout, stderr)


def run_checked(recorder, case, command, *, expected, **kwargs):
    stdout = recorder.run(command, expected=expected, separate_stderr=True, **kwargs)
    stderr = (recorder.directory / recorder.commands[-1]['stderr_log']).read_text(encoding='utf-8')
    check(case, stdout, stderr)


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', mode='reference-only', f0_references_verified=False,
                  native_reference_programs_verified=False, cases=[])
    require(struct.calcsize('P') == 8, '64-bit reference host required')
    root = recorder.directory / 'reference-values'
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
        if status == 'rejected':
            for command in ([compiler, 'check', source], [compiler, 'build', source, '-o', binary, '--cc', cc, *bindings]):
                run_checked(recorder, case, command, expected=1)
                require(not binary.exists() and not binary.with_suffix('.c').exists(), 'static rejection emitted artifacts')
        else:
            run_checked(recorder, case, [compiler, 'run', source, *bindings], expected=0)
            recorder.run([compiler, 'build', source, '-o', binary, '--cc', cc, *bindings], kind='native_build_failure')
            require(binary.is_file() and binary.with_suffix('.c').is_file(), 'native build did not produce C and binary')
            copied = standalone / (case['id'] + suffix)
            shutil.copy2(binary, copied)
            run_checked(recorder, case, [copied], expected=0, cwd=standalone, env={**os.environ, 'PATH': ''})
            row.update(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(binary))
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
        ctx.report.update(compiler_sha256=digest(compiler), reference_values={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_values'])

    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-values', run, tools=('cc',)),), complete_acceptance=False)
    print('reference-values ' + report['status'] + ' (reference only; F0 not verified)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

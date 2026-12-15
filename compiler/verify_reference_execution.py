"""Frozen reference execution priors for B9 / B10; Stage 0 reference only, not F0.

The cases fix what F0 reference execution must reproduce once checked
references reach Prepared / Checked (A4c-R): writes through exclusive
parameters in loops and reborrow chains, field writes and disjoint field
borrows, shared reads of embedded subobjects, Copy updates of a linear host,
observable call order, a Trap with a live reference, and three static
rejections. C5114-C5122 add the B10 vector element view priors: shared /
exclusive slices, subslices, swaps, Copy record fields through an element,
a bounds Trap and two static rejections. C5123-C5127 cover linear
elements (L21): shared and exclusive views, replace through a view, and
rejected overwrites and moves out of a shared view. Values, events and ledgers are written down before running.
"""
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
FIXTURES = ROOT / 'compiler/fixtures/references/execution.json'
IDS = [f'C{i}' for i in range(5100, 5128)]
COUNTS = {'returned': 19, 'trapped': 2, 'rejected': 7}
VALUES = {'C5100': 10, 'C5101': 7, 'C5102': 49, 'C5103': 23, 'C5104': 55,
          'C5105': 3, 'C5106': 6, 'C5107': 15, 'C5108': 52, 'C5109': 1234,
          'C5114': 10, 'C5115': 246, 'C5116': 1564, 'C5117': 4321, 'C5118': 17, 'C5119': 334,
          'C5123': 9, 'C5124': 1020, 'C5125': 71}
EVENTS = {'C5109': [1, 2, 3, 4]}
LEDGERS = {'C5105': [[{'id': 0, 'type': 'Ticket', 'capabilities': ['Live']}], [0],
                     [{'resource': 0, 'capability': 'Live'}]],
           **{k: [[{'id': i, 'type': 'Ticket', 'capabilities': ['Live']} for i in (0, 1)], order,
                  [{'resource': i, 'capability': 'Live'} for i in order]]
              for k, order in (('C5123', [1, 0]), ('C5124', [1, 0]), ('C5125', [0, 1]))}}
TRAPS = {'C5110': ('E4010', b'*p/d'), 'C5120': ('E4006', b'slice_get(s,2)')}
REJECTIONS = {'C5111': 'E2007', 'C5112': 'E3002', 'C5113': 'E3001', 'C5121': 'E3006', 'C5122': 'E2007',
              'C5126': 'E3002', 'C5127': 'E3005'}


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_execution_mismatch', message)


def validate(data):
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'reference-execution'
            and data.get('scope') == 'stage0-reference-only'
            and data.get('range') == 'C5100-C5149', 'wrong reference execution scope')
    cases = data['cases']
    require([c['id'] for c in cases] == IDS, 'missing reference execution cases')
    require(len({c['name'] for c in cases}) == len(cases), 'duplicate case name')
    counts = dict.fromkeys(COUNTS, 0)
    for c in cases:
        require(type(c['source']) is str and c['source'], 'missing source')
        source = c['source'].encode()
        require(hashlib.sha256(source).hexdigest() == c['source_sha256'], 'frozen source changed')
        require(c['bindings'] == {k: v for k, v in reference.HOST_BINDINGS.items()
                                  if 'extern fn ' + k + '(' in c['source']}, 'unexpected host bindings')
        require(c['events'] == EVENTS.get(c['id'], []), 'invalid event prior')
        e = c['expected']
        require(e.get('status') in COUNTS, 'unknown outcome')
        counts[e['status']] += 1
        if e['status'] == 'returned':
            require(set(e) == {'status', 'value', 'issued', 'consumed', 'capabilities_consumed', 'choices_used'},
                    'incomplete returned prior')
            require(type(e['value']) is int and e['value'] == VALUES.get(c['id']), 'invalid value prior')
            require(type(e['choices_used']) is int and e['choices_used'] == 0, 'invalid choice prior')
            require(protocol.exact([e['issued'], e['consumed'], e['capabilities_consumed']],
                                   LEDGERS.get(c['id'], [[], [], []])), 'invalid identity or capability prior')
        elif e['status'] == 'trapped':
            code, anchor = TRAPS.get(c['id'], (None, None))
            require(set(e) == {'status', 'code', 'byte_offset'} and e['code'] == code
                    and type(e['byte_offset']) is int and anchor is not None
                    and e['byte_offset'] == source.find(anchor) >= 0, 'invalid Trap prior')
        else:
            require(not c['events'] and set(e) == {'status', 'code'}
                    and e['code'] == REJECTIONS.get(c['id']), 'invalid static prior')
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
    root = recorder.directory / 'reference-execution'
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
            for command in ([compiler, 'check', source],
                            [compiler, 'build', source, '-o', binary, '--cc', cc, *bindings]):
                run_checked(recorder, case, command, expected=1)
                require(not binary.exists() and not binary.with_suffix('.c').exists(),
                        'static rejection emitted artifacts')
        else:
            exit_code = 0 if status == 'returned' else 3
            run_checked(recorder, case, [compiler, 'run', source, *bindings], expected=exit_code)
            recorder.run([compiler, 'build', source, '-o', binary, '--cc', cc, *bindings], kind='native_build_failure')
            require(binary.is_file() and binary.with_suffix('.c').is_file(), 'native build did not produce C and binary')
            copied = standalone / (case['id'] + suffix)
            shutil.copy2(binary, copied)
            run_checked(recorder, case, [copied], expected=exit_code, cwd=standalone,
                        env={**os.environ, 'PATH': ''}, kind='native_execution_failure')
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
        ctx.report.update(compiler_sha256=digest(compiler), reference_execution={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_execution'])

    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-execution', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('reference-execution ' + report['status'] + ' (reference only; F0 not verified)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

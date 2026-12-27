"""A6 single-file F0 cases and the lexical authority boundary for private primitives."""
import argparse
import os
import shutil
from pathlib import Path

from compiler import verify_generic_native as native
from compiler import verify_project_priors as priors
from compiler import verify_reference_model as references
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest

GRANTS = [dict(function=0, operation=1), dict(function=1, operation=2)]
DECL = 'unsafe extern fn raw() -> i32;\n'
MARKERS = DECL + 'fn f() -> i32 { unsafe { { unsafe { return raw(); } } } }'


def success(cid, source, value, tickets=False):
    output = priors.expected_result(value, tickets, False)
    return dict(id=cid, source=source, grants=GRANTS if tickets else [],
                expected=dict(status='ok', exit=0, output=output))


def rejection(cid, source, code, line, column, reason, tickets=False, stage=4):
    return dict(id=cid, source=source, grants=GRANTS if tickets else [], expected=dict(
        status='rejected', stage0=dict(code=code, line=line, column=column),
        f0=dict(stage=stage, code=reason, line=line, column=column)))


def fixtures():
    cases = []
    failures = {'A6-06': 15, 'A6-07': 11, 'A6-08': 2, 'A6-09': 1}
    for prior in priors.fixtures()['cases']:
        cid, source, expected = prior['id'], prior['single'], prior['single_outcome']
        tickets = prior['provider'] == 'ticket'
        if isinstance(expected, str):
            _, line, column, code = expected.split(':')
            cases.append(rejection(cid, source, code, int(line), int(column), failures[cid], tickets))
        else:
            cases.append(success(cid, source, expected, tickets))

    ticket = cases[2]['source']
    block = 'unsafe { return issue_raw(); }'
    cases += [
        success('nested', ticket.replace(block, 'unsafe { unsafe {} { return issue_raw(); } }'), 7, True),
        success('empty', 'fn main() -> i32 { unsafe {} unsafe {} unsafe { return 7; } }', 7),
        success('plain', 'fn main()->i32 { {} {} { return 7; } }', 7),
        rejection('unmarked', ticket.replace(block, 'return issue_raw();'), 'E1014', 8, 12, 22, True),
        rejection('after', ticket.replace('unsafe { release_raw(t); }', 'unsafe {} release_raw(t);'),
                  'E1014', 16, 15, 22, True),
        rejection('public', 'pub ' + DECL + 'fn main() {}', 'E0002', 1, 1, 2, stage=3),
        rejection('next-function', DECL + 'fn a() -> i32 { unsafe { return raw(); } } '
                  'fn main() -> i32 { return raw(); }', 'E1014', 2, 70, 22),
    ]
    for name, body, column, code, reason in [
        ('dead', 'return 7; return raw();', 37, 'E1014', 22),
        ('loop', 'while false { return raw(); } return 7;', 41, 'E1014', 22),
        ('else', 'if true { unsafe { return raw(); } } else { return raw(); }', 71, 'E1014', 22),
        ('sibling', 'unsafe { let x = raw(); } return raw();', 53, 'E1014', 22),
        ('shadow', 'let raw = 1; unsafe { return raw(); }', 49, 'E2001', 5),
    ]:
        cases.append(rejection(name, DECL + 'fn main() -> i32 { ' + body + ' }\n', code, 2, column, reason))
    for case in references.fixtures():
        if case['id'] in {'C4852', 'C4853', 'C4854', 'C4855', 'C4856'}:
            error = case['expected']['diagnostic']
            cases.append(rejection(case['id'], case['source'], 'E0002', 1, error['byte_offset'] + 1, error['code']))
    cases.append(success('source-reference', 'fn z(x:&i32)->i32{return *x;} fn main()->i32{let a=3;return z(&a);}', 3))
    return cases


def check_markers(raw):
    # Function 0 is external, its empty body is block 0. Blocks close inside out.
    expected = [[[0, 0]], [[1, MARKERS.rindex('unsafe')], [3, MARKERS.index('unsafe', len(DECL))]]]
    native.require(isinstance(raw, list) and len(raw) == 24 and protocol.exact(raw[0], 9)
                   and protocol.exact(raw[6], [[[1, 7, 13], 0]]) and protocol.exact(raw[-2:], expected),
                   'trusted declaration or unsafe block identity lost')


def accept(recorder, compiler, cc, result):
    result.update(f0_projects_verified=False, status='incomplete')
    cases = fixtures()
    root = recorder.directory / 'project-singles'
    programs = result['programs'] = {}
    native.run_cases(recorder, compiler, cc, programs, cases, root.name,
                     {c['id'] for c in cases}, 'single_files_verified')
    for case in cases:
        if case['expected']['status'] == 'ok':
            flags = ['--bind', 'issue_raw=issue', '--bind', 'release_raw=consume'] if case['grants'] else []
            src = root / case['id'] / 'input.cappu'
            vm = recorder.run([compiler, 'run', src, *flags], separate_stderr=True)
            protocol.require_equal(case, protocol.decode(vm), case['expected']['output'], 'vm_mismatch')

    src = root / 'markers.cappu'
    src.write_bytes(MARKERS.encode())
    parser = root / ('parser.exe' if os.name == 'nt' else 'parser')
    recorder.run([compiler, 'build', COMPILER_MANIFEST, '-o', parser, '--cc', cc, *QUERY_BUILD],
                 kind='native_build_failure')
    isolated = root / 'standalone'
    shutil.copy2(parser, isolated / parser.name)
    outputs = []
    for mode, command in [('vm', [compiler, 'run', COMPILER_MANIFEST]), ('native', [isolated / parser.name])]:
        target = root / (mode + '-markers.json')
        recorder.run([*command, '--input', src, '--output', target, '--fuel', '50000000'],
                     cwd=isolated, env={**os.environ, 'PATH': ''} if mode == 'native' else None)
        check_markers(protocol.decode(target.read_text(encoding='utf-8')))
        outputs.append(target.read_bytes())
    native.require(outputs[0] == outputs[1], 'VM/native unsafe markers differ')

    # An unsafe block grants no host operation. Keep old outputs untouched.
    copied = root / 'standalone' / ('emitter.exe' if os.name == 'nt' else 'emitter')
    packet = root / 'no-grants.bin'
    packet.write_bytes(native.encode({**cases[2], 'grants': []}))
    target = root / 'no-grants.c'
    for mode, command in [('vm', [compiler, 'run', native.DRIVER]), ('native', [copied])]:
        target.write_bytes(b'previous C\n')
        output = recorder.run([*command, '--input', packet, '--output', target, '--fuel', '500000000'],
                              expected=14, env={**os.environ, 'PATH': ''} if mode == 'native' else None)
        native.require(protocol.exact(native.outcome(output), dict(stage=4, code=5, position={
            'Some': dict(byte_offset=57, line=4, column=18)})), 'missing grant accepted or misdiagnosed')
        native.require(target.read_bytes() == b'previous C\n', 'missing grant replaced the old output')
    result.update(status='passed', markers_verified=True, missing_grant_rejected=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)

    def run(ctx):
        binary = args.cappu.resolve()
        ctx.report.update(compiler_sha256=digest(binary), project_singles={})
        accept(ctx.recorder, binary, ctx.cc, ctx.report['project_singles'])

    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('project-singles', run, tools=('cc',)),),
                              timeout=900, complete_acceptance=False)
    print('A6 single files:', report['status'])
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

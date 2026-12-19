"""Stage 0 VM/native priors for G4 generic combinations; no F0 implementation claim."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct

from compiler import verify_scalar_reference as protocol
from compiler.verify_reference_execution import run_checked
from compiler.verify_lexer import digest

FIXTURES = Path(__file__).parent / 'fixtures/generics/combinations.json'


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('generic_combinations_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('scope') == 'stage0-generic-combinations', 'wrong prior scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'GC-{i:02d}' for i in range(1, 14)], 'missing G4 priors')
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
        require(c['expected']['status'] in ('returned', 'rejected'), 'unknown prior outcome')
    return cases


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', mode='stage0-only', f0_generics_verified=False,
                  native_combination_priors_verified=False, cases=[])
    require(struct.calcsize('P') == 8, '64-bit reference host required')
    root = recorder.directory / 'generic-combinations'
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
    result.update(status='passed', native_combination_priors_verified=True)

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
        ctx.report.update(compiler_sha256=digest(compiler), generic_combinations={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['generic_combinations'])

    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('generic-combinations', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('generic-combinations ' + report['status'] + ' (reference only; F0 combinations not verified)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

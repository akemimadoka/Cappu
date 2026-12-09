"""Compile and execute C emitted by the actual Cappu-written scalar backend."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_lexer, verify_scalar_reference as reference

DRIVER = ROOT / 'compiler/c11-driver/cappu.toml'


class C11Failure(verify_lexer.LexerFailure):
    pass


def observation(stage=0, code=0, position=None):
    return reference.returned({'stage': stage, 'code': code,
                               'position': {'None': True} if position is None else {'Some': position}})


def expected(case):
    if case['group'] in {'N01', 'N03'}:
        return 0, 0, None
    if case['group'] == 'N02':
        e = case['expected']['diagnostic']
        return (3 if e['phase'] == 1 else 4), e['code'], e['byte_offset']
    e = case['expected']['backend_diagnostic']
    return 5, e['code'], e['byte_offset']


def check_driver(name, output, stage, code, position):
    actual = reference.decode(output)
    if not reference.exact(actual, observation(stage, code, position)):
        raise C11Failure('outcome_mismatch', f'{name}: wrong C11 driver observation: {actual}')


def check_resource(name, output):
    codes = re.findall(r'error\[(E[0-9]+)\]', output)
    if codes != ['E4004'] or '"status"' in output:
        raise C11Failure('resource_mismatch', f'{name}: expected execution resource error: {output}')


def accept(recorder, compiler, cc, report=None):
    cases = reference.fixtures()
    result = report if report is not None else {}
    result.update(status='incomplete', mode='actual-cappu-c11',
                  cappu_c11_producer_verified=False, cases=[], io_controls=[], resource_controls=[])
    root = recorder.directory / 'f0-c11'
    root.mkdir()
    suffix = '.exe' if os.name == 'nt' else ''
    emitter = root / ('cappu-c11' + suffix)
    recorder.run([compiler, 'build', DRIVER, '-o', emitter, '--cc', cc, *verify_lexer.QUERY_BUILD], kind='native_build_failure')
    isolated = root / 'standalone'
    isolated.mkdir()
    copied = isolated / emitter.name
    shutil.copy2(emitter, copied)
    result.update(emitter=copied.relative_to(recorder.directory).as_posix(),
                  emitter_sha256=verify_lexer.digest(copied),
                  emitter_c_sha256=verify_lexer.digest(emitter.with_suffix('.c')))
    successful = None
    for case in cases:
        folder = root / case['id']
        folder.mkdir()
        source = folder / 'source input.cappu'
        source.write_bytes(case['source'].encode('utf-8'))
        stage, code, at = expected(case)
        position = None if at is None else verify_lexer.position(source.read_bytes(), at)
        status = 10 + stage if stage else 0
        targets = []
        for mode in ('vm', 'native'):
            target = folder / (mode + '.c')
            command = [compiler, 'run', DRIVER] if mode == 'vm' else [copied]
            output = recorder.run([*command, '--input', source, '--output', target, '--fuel', '50000000'],
                                  expected=status, cwd=isolated,
                                  env={**os.environ, 'PATH': ''} if mode == 'native' else None,
                                  kind='execution_failure')
            check_driver(case['id'], output, stage, code, position)
            if target.exists() != (stage == 0):
                raise C11Failure('output_mismatch', f"{case['id']}: wrong output file presence")
            targets.append(target)
        record = {'id': case['id'], 'group': case['group'], 'status': 'passed',
                  'directory': folder.relative_to(recorder.directory).as_posix(),
                  'source_sha256': verify_lexer.digest(source), 'stage': stage, 'code': code}
        if stage == 0:
            if targets[0].read_bytes() != targets[1].read_bytes():
                raise C11Failure('codegen_mismatch', f"{case['id']}: VM/native emitters produced different C")
            target = folder / ('program' + suffix)
            recorder.run([cc, '-std=c11', '-O0', '-Wall', '-Wextra', targets[1], '-o', target],
                         kind='generated_c_build_failure')
            binary = isolated / (case['id'] + suffix)
            shutil.copy2(target, binary)
            expected_exit = 0 if case['group'] == 'N01' else 3
            reference.check_outcome(case, recorder.run([binary], expected=expected_exit, cwd=isolated,
                                    env={**os.environ, 'PATH': ''}, kind='generated_execution_failure'))
            reference.check_outcome(case, recorder.run([compiler, 'run', source], expected=expected_exit,
                                                       kind='reference_execution_failure'))
            record.update(c_sha256=verify_lexer.digest(targets[1]),
                          binary=binary.relative_to(recorder.directory).as_posix(),
                          binary_sha256=verify_lexer.digest(binary))
            if successful is None and case['group'] == 'N01':
                successful = binary
        elif case['group'] == 'N02':
            output = recorder.run([compiler, 'check', source], expected=1, kind='decision_mismatch')
            reference.check_diagnostic(case, output, case['expected']['seed_diagnostic'])
        else:
            recorder.run([compiler, 'check', source], kind='decision_mismatch')
        result['cases'].append(record)

    # Real resource exhaustion must not become a language-domain Trap.
    output = recorder.run([successful, '--fuel', '0'], expected=3, cwd=isolated,
                          env={**os.environ, 'PATH': ''}, kind='resource_control_failure')
    check_resource('generated-fuel', output)
    recorder.run([successful, '--fuel', 'bad'], expected=2, cwd=isolated,
                 env={**os.environ, 'PATH': ''}, kind='resource_control_failure')
    result['resource_controls'] = [{'name': 'generated-fuel', 'status': 'passed', 'code': 'E4004'},
                                   {'name': 'generated-usage', 'status': 'passed', 'exit': 2}]

    controls = [('missing-input', b'fn main(){}', 1, 2, None, None),
                ('invalid-utf8', bytes([255]), 2, 1, {'byte_offset': 0, 'line': 1, 'column': 1}, None),
                ('syntax-error', b'fn main( {', 3, 35, {'byte_offset': 9, 'line': 1, 'column': 10}, None),
                ('read-allocation', b'fn main(){}', 1, 4, None, 0),
                ('existing-output', b'fn main(){}', 6, 2, None, None)]
    for name, data, stage, code, position, budget in controls:
        folder = root / name
        folder.mkdir()
        for mode in ('vm', 'native'):
            source = folder / (mode + '-input.cappu')
            target = folder / (mode + '-output.c')
            if name != 'missing-input':
                source.write_bytes(data)
            if name == 'existing-output':
                target.write_bytes(b'preserved')
            command = [compiler, 'run', DRIVER] if mode == 'vm' else [copied]
            options = ['--input', source, '--output', target, '--fuel', '50000000']
            if budget is not None:
                options += ['--heap-budget', str(budget)]
            output = recorder.run([*command, *options], expected=10 + stage, cwd=isolated,
                                  env={**os.environ, 'PATH': ''} if mode == 'native' else None,
                                  kind='io_control_failure')
            check_driver(name, output, stage, code, position)
            if name == 'existing-output':
                if target.read_bytes() != b'preserved':
                    raise C11Failure('output_mismatch', 'existing C output was overwritten')
            elif target.exists():
                raise C11Failure('output_mismatch', f'{name}: output created on failure')
        result['io_controls'].append({'name': name, 'status': 'passed',
            'directory': folder.relative_to(recorder.directory).as_posix(),
            'inputs': {mode: verify_lexer.digest(folder / (mode + '-input.cappu'))
                       if (folder / (mode + '-input.cappu')).exists() else None for mode in ('vm', 'native')},
            'outputs': {mode: verify_lexer.digest(folder / (mode + '-output.c'))
                        if (folder / (mode + '-output.c')).exists() else None for mode in ('vm', 'native')}})

    probe = root / 'writer-control'
    probe.mkdir()
    source = probe / 'main.cappu'
    source.write_text('import compiler::c11_writer as out;\n'
        'fn main()->bool{let mut w=out::create();out::byte(&mut w,65);'
        'let failed=out::failed(&w);let status=out::write(w);return failed&&status==4;}\n', encoding='utf-8')
    manifest = probe / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
        + json.dumps(verify_lexer.COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    writer_binary = probe / ('writer-control' + suffix)
    recorder.run([compiler, 'build', manifest, '-o', writer_binary, '--cc', cc, *verify_lexer.QUERY_BUILD], kind='native_build_failure')
    writer_copy = isolated / writer_binary.name
    shutil.copy2(writer_binary, writer_copy)
    for mode in ('vm', 'native'):
        target = probe / (mode + '.c')
        command = [compiler, 'run', manifest] if mode == 'vm' else [writer_copy]
        actual = reference.decode(recorder.run([*command, '--output', target, '--heap-budget', '0'],
                         cwd=isolated, env={**os.environ, 'PATH': ''} if mode == 'native' else None,
                         kind='allocation_control_failure'))
        if not reference.exact(actual, reference.returned(True)) or target.exists():
            raise C11Failure('allocation_control_failure', 'failed writer created partial C output')
    result['writer_control'] = {'status': 'passed', 'source_sha256': verify_lexer.digest(source),
        'binary': writer_copy.relative_to(recorder.directory).as_posix(),
        'binary_sha256': verify_lexer.digest(writer_copy),
        'c_sha256': verify_lexer.digest(writer_binary.with_suffix('.c'))}
    result.update(status='passed', cappu_c11_producer_verified=True)
    return result


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', required=True, type=Path)
    parser.add_argument('--cc')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    def run(ctx):
        binary = args.cappu.resolve()
        if not binary.is_file():
            raise verify.Failure('tool_missing', 'stage 0 executable is missing', incomplete=True)
        ctx.report['compiler_sha256'] = verify_lexer.digest(binary)
        ctx.report['f0_c11_manifest_sha256'] = verify_lexer.digest(reference.FIXTURES)
        ctx.report['f0_c11'] = {}
        accept(ctx.recorder, binary, ctx.cc, ctx.report['f0_c11'])
    gate = verify.Gate('f0-c11', run, tools=('cc',))
    directory = (args.output or ROOT / 'build/f0-c11' / uuid.uuid4().hex).resolve()
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        report = verify.run_gates(directory, args.timeout, gates=(gate,), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f'verification[incomplete]: {error}', file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"Cappu C11 {report['status']} (scoped): {directory / 'report.json'}", flush=True)
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

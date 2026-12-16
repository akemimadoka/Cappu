"""Execute F0-generated C for reference programs (A4c-R R3 / B9) against the frozen priors."""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct

from compiler import verify_cleanup_ir as cleanup
from compiler import verify_reference_checked as checked
from compiler import verify_reference_execution as execution
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'compiler/resource-driver/src/main.cappu'
RUN = [f'C{i}' for i in range(5100, 5111)]
STATIC = ['C5111', 'C5112', 'C5113']
VM = ('C5100', 'C5105')
OPERATIONS = dict(issue=1, consume=2, observe=4)
EMITTER_EXITS = (0, 11, 12, 13, 14, 15, 16)


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_native_mismatch', message)


def driver():
    """The resource emitter with the sealed reference entry instead of the default one."""
    text = DRIVER.read_text(encoding='utf-8')
    old = 'clean::analyze_inflight(lowered, 64, &lowered_grants)'
    require(text.count(old) == 1, 'resource emitter entry changed')
    return text.replace(old, 'clean::analyze_references(lowered, 64, &lowered_grants)')


def encode(case):
    grants = [(i, OPERATIONS[case['bindings'][n]]) for i, n in enumerate(cleanup.function_names(case['source']))
              if n in case['bindings']]
    require(len(grants) == len(case['bindings']), f"{case['id']}: unbound host function")
    return cleanup.encode(case['source'], grants)


def outcome(text):
    value = protocol.decode(text)
    require(type(value) is dict and value.get('status') == 'returned', f'emitter did not return: {text}')
    return value['value']


def static_outcome(case):
    """A static rejection stops in the checker (emitter stage 4) with the Checked prior's code and position."""
    e = {c['id']: c for c in checked.fixtures()}[case['id']]['expected']
    return dict(stage=4, code=e['code'], position={'Some': position(case['source'].encode(), e['at'])})


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', reference_native_verified=False, cases=[])
    require(struct.calcsize('P') == 8, '64-bit reference host required')
    cases = {c['id']: c for c in execution.fixtures()}
    root = recorder.directory / 'reference-native'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    folder = root / 'emitter'
    folder.mkdir()
    (folder / 'main.cappu').write_text(driver(), encoding='utf-8')
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix())
                        + '\n', encoding='utf-8')
    suffix = '.exe' if os.name == 'nt' else ''
    emitter = folder / ('emitter' + suffix)
    recorder.run([compiler, 'build', manifest, '-o', emitter, '--cc', cc], kind='native_build_failure')
    copied = standalone / emitter.name
    shutil.copy2(emitter, copied)
    empty_path = {**os.environ, 'PATH': ''}
    for cid in [*RUN, *STATIC]:
        case = cases[cid]
        work = root / cid
        work.mkdir()
        payload = work / 'input.bin'
        payload.write_bytes(encode(case))
        row = dict(id=cid, status='incomplete', input_sha256=digest(payload))
        result['cases'].append(row)
        modes = ('vm', 'native') if cid in VM else ('native',)
        outcomes, targets = [], []
        for mode in modes:
            target = work / (mode + '.c')
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            text = recorder.run([*command, '--input', payload, '--output', target, '--fuel', '500000000'],
                                expected=EMITTER_EXITS, cwd=standalone, env=empty_path if mode == 'native' else None)
            outcomes.append(outcome(text))
            targets.append(target)
        require(all(protocol.exact(o, outcomes[0]) for o in outcomes), f'{cid}: VM/native emitter outcomes differ')
        if cid in STATIC:
            require(protocol.exact(outcomes[0], static_outcome(case)), f'{cid}: wrong static refusal {outcomes[0]}')
            require(not any(t.exists() for t in targets), f'{cid}: refused program wrote C')
            row['status'] = 'rejected'
            continue
        require(outcomes[0]['stage'] == 0, f'{cid}: emitter failed: {outcomes[0]}')
        require(all(t.read_bytes() == targets[0].read_bytes() for t in targets), f'{cid}: VM/native generated C differs')
        binary = work / ('program' + suffix)
        recorder.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', targets[-1], '-o', binary],
                     kind='generated_c_build_failure')
        program = standalone / (cid + suffix)
        shutil.copy2(binary, program)
        exit_code = 0 if case['expected']['status'] == 'returned' else 3
        execution.run_checked(recorder, case, [program], expected=exit_code, cwd=standalone, env=empty_path,
                              kind='generated_execution_failure')
        row.update(status='passed', c_sha256=digest(targets[-1]), binary_sha256=digest(program))
    result.update(status='passed', reference_native_verified=True)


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
        ctx.report.update(compiler_sha256=digest(compiler), reference_native={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_native'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-native', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('reference-native ' + report['status'])
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

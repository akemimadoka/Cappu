"""Execute C11 emitted by Cappu's resource backend from the checked cleanup owner.

Every supported cleanup case is emitted by the natively built F0 driver, compiled
with the C compiler and run standalone with an empty PATH. Its observe events,
stdout and exit code must equal both the cleanup prior and the Stage 0 reference
run, including cases whose cleanup is guarded by runtime flags. Cases that need
the resource ledger must be reported as outside this unit (stage 5, code 10),
never emitted.
"""
import argparse
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import verify_c11
from compiler import verify_cleanup_ir as cleanup
from compiler import verify_resource_reference as reference
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position

DRIVER = ROOT / 'compiler/resource-driver/cappu.toml'
FIXTURES = cleanup.FIXTURES
# This unit: cleanup with and without runtime flags, without capability resources.
SUPPORTED = ('C900', 'C901', 'C902', 'C903', 'C904', 'C905', 'C906', 'C907', 'C908', 'C909', 'C911', 'C912',
             'C916', 'C917')
LEDGER = ('C910',)
VM_CASES = ('C900', 'C905', 'C912')
# The driver exits 10 + stage on failure.
EMITTER_EXITS = (0, 11, 12, 13, 14, 15, 16)
EMPTY_LEDGER = dict(issued=[], consumed=[], capabilities_consumed=[], choices_used=0)
# Domain errors in expression shapes the fixtures do not cover; the expected
# position comes from the Stage 0 reference run, not from the emitter.
PRELUDE = ('extern fn observe(tag:usize);class Note{pub tag:usize,drop(&mut self){observe(self.tag);}}'
           'struct P{a:usize,b:usize}')
TRAP_PROBES = {
    'trap-parenthesized': 'fn main(){let n=Note{tag:1};let a:usize=1;let b:usize=0;observe((a+1)/b);}',
    'trap-projection': 'fn main(){let n=Note{tag:1};let p=P{a:1,b:0};observe(p.a/p.b);}',
    'trap-callee-local': 'fn f(x:usize)->usize{let k=Note{tag:x};return x*18446744073709551615;}fn main(){let n=Note{tag:1};observe(f(2));}',
    'trap-negate': 'fn main(){let n=Note{tag:1};let a:i32=-2147483647;let b=a-1;observe(5);let c=-b;}',
}
# A large Copy type that is declared but never used must not grow the
# cleanup stack: the receiver copy lives in a heap cell, not a cap_value local.
SCALE_PROBE = ('scale-receiver', 'extern fn observe(tag:usize);class Note{pub tag:usize,drop(&mut self){observe(self.tag);}}'
               'struct Big0{a:u32}' + ''.join(f'struct Big{i}{{a:Big{i-1},b:Big{i-1}}}' for i in range(1, 21))
               + 'fn main(){let n=Note{tag:7};}')
# Flag mutations of generated C and the flagged cases whose observed cleanup
# they must change, derived from each prior's control flow:
# no-clear (moves leave the flag set) re-cleans a cell moved on the taken path;
# no-set (initialization leaves it clear) skips a cell still owned at cleanup.
# Declarations ("unsigned char cap_flagN=0;") are kept.
FLAG_MUTATIONS = {
    'no-clear': ((re.compile(r'(?<!unsigned char )(cap_flag[0-9]+)=0;'), r'\1=1;'), ('C900', 'C902', 'C904', 'C909')),
    'no-set': ((re.compile(r'(cap_flag[0-9]+)=1;'), r'\1=0;'), ('C901', 'C902', 'C904', 'C908')),
}
# C911 traps before the scope cleanup, so neither mutation is observable.
FLAG_SILENT = ('C911',)
# A void field has no C storage; the struct and its JSON printer must still
# compile under -Werror, and the program must match Stage 0.
VOID_PROBE = ('void-field', 'extern fn observe(tag:usize);class Note{pub tag:usize,drop(&mut self){observe(self.tag);}}'
              'struct Marker{a:void}fn unit(){}fn main(){let m=Marker{a:unit()};let n=Note{tag:7};}')
OWNER_CONTROL = ('import compiler::c11_resource as c;import compiler::resource_plan as plan;'
                 'fn bad(p:plan::Program){let _=c::emit(&p);}fn main(){}')


def require(condition, message):
    if not condition:
        raise verify_c11.C11Failure('outcome_mismatch', message)


def expectations():
    """Expected outcomes of the supported cases, keyed by case ID."""
    execution = {c['id']: c for c in reference.fixtures('execution')}
    expected = {}
    for case_id in SUPPORTED:
        if case_id in execution:
            expected[case_id] = execution[case_id]['expected']
        else:
            expected[case_id] = dict(status='returned', value=None, **EMPTY_LEDGER)
    return expected


def driver_outcome(text):
    value = protocol.decode(text)
    require(type(value) is dict and value.get('status') == 'returned', f'emitter did not return: {text}')
    return value['value']


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', resource_codegen_verified=False, cases=[], controls=[])
    cases, rejected = cleanup.fixtures()
    expected = expectations()
    ids = {c['id'] for c in cases}
    require(set(SUPPORTED) | set(LEDGER) <= ids, 'missing supported cleanup cases')
    require(any(c['flags'] for c in cases if c['id'] in SUPPORTED), 'no supported case exercises runtime flags')
    root = recorder.directory / 'resource-c11'
    root.mkdir()
    isolated = root / 'standalone'
    isolated.mkdir()
    suffix = '.exe' if os.name == 'nt' else ''
    emitter = root / ('emitter' + suffix)
    recorder.run([compiler, 'build', DRIVER, '-o', emitter, '--cc', cc], kind='native_build_failure')
    copied = isolated / emitter.name
    shutil.copy2(emitter, copied)
    result.update(emitter_sha256=digest(copied), emitter_c_sha256=digest(emitter.with_suffix('.c')))
    native_env = {**os.environ, 'PATH': ''}

    def emit(name, source, modes=('native',)):
        folder = root / name
        folder.mkdir()
        payload = folder / 'input.bin'
        payload.write_bytes(cleanup.encode(source))
        (folder / 'input.cappu').write_bytes(source.encode('utf-8'))
        outcomes, targets = [], []
        for mode in modes:
            target = folder / (mode + '.c')
            command = [compiler, 'run', DRIVER] if mode == 'vm' else [copied]
            text = recorder.run([*command, '--input', payload, '--output', target, '--fuel', '500000000'],
                                expected=EMITTER_EXITS, cwd=isolated, env=native_env if mode == 'native' else None)
            outcomes.append(driver_outcome(text))
            targets.append(target)
        require(all(protocol.exact(o, outcomes[0]) for o in outcomes), f'{name}: VM/native emitter outcomes differ')
        if outcomes[0]['stage'] == 0:
            require(all(t.read_bytes() == targets[0].read_bytes() for t in targets), f'{name}: VM/native generated C differs')
        else:
            require(not any(t.exists() for t in targets), f'{name}: failed emitter wrote output')
        return folder, outcomes[0], targets[-1]

    def execute(name, folder, target, source, bindings):
        binary = folder / ('program' + suffix)
        recorder.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', target, '-o', binary],
                     kind='generated_c_build_failure')
        standalone = isolated / (name + suffix)
        shutil.copy2(binary, standalone)
        generated = recorder.run([standalone], expected=(0, 3), separate_stderr=True, cwd=isolated, env=native_env,
                                 kind='generated_execution_failure')
        generated_code = recorder.commands[-1]['exit']
        generated_err = (recorder.directory / recorder.commands[-1]['stderr_log']).read_text(encoding='utf-8')
        arguments = [a for k, v in bindings.items() for a in ('--bind', f'{k}={v}')]
        ref = recorder.run([compiler, 'run', folder / 'input.cappu', *arguments], expected=(0, 3), separate_stderr=True,
                           kind='reference_execution_failure')
        ref_code = recorder.commands[-1]['exit']
        ref_err = (recorder.directory / recorder.commands[-1]['stderr_log']).read_text(encoding='utf-8')
        return standalone, (generated, generated_err, generated_code), (ref, ref_err, ref_code)

    successful = None
    flagged = []
    for case in cases:
        modes = ('vm', 'native') if case['id'] in VM_CASES else ('native',)
        folder, outcome, target = emit(case['id'], case['source'], modes)
        row = dict(id=case['id'], directory=folder.relative_to(recorder.directory).as_posix(),
                   input_sha256=digest(folder / 'input.bin'))
        if case['id'] not in SUPPORTED:
            require(outcome['stage'] == 5 and outcome['code'] == 10,
                    f"{case['id']}: the ledger must be outside this unit: {outcome}")
            row['status'] = 'unsupported'
            result['cases'].append(row)
            continue
        require(outcome['stage'] == 0, f"{case['id']}: emitter failed: {outcome}")
        want = expected[case['id']]
        oracle = dict(id=case['id'], source=case['source'], events=case['events'], expected=want)
        bindings = {'observe': 'observe'}
        standalone, generated, ref = execute(case['id'], folder, target, case['source'], bindings)
        exit_code = 0 if want['status'] == 'returned' else 3
        for stdout, stderr, code in (generated, ref):
            require(code == exit_code, f"{case['id']}: exit {code}, expected {exit_code}")
            reference.check(oracle, stdout, stderr)
        row.update(status='passed', c_sha256=digest(target), binary_sha256=digest(standalone))
        result['cases'].append(row)
        if case['flags']:
            flagged.append((case, oracle, target))
        if successful is None and want['status'] == 'returned':
            successful = standalone
    # Flags are load-bearing. Each mutation must change the observed cleanup in
    # exactly the cases where the prior's control flow makes it visible.
    require({c['id'] for c, _, _ in flagged} == set(FLAG_MUTATIONS['no-clear'][1]) | set(FLAG_MUTATIONS['no-set'][1])
            | set(FLAG_SILENT), 'flag mutation expectations do not cover the flagged cases')
    for case, oracle, target in flagged:
        for kind, (pattern, visible) in FLAG_MUTATIONS.items():
            name = f"{case['id']}-{kind}"
            folder = root / name
            folder.mkdir()
            text = target.read_text(encoding='utf-8')
            mutated = pattern[0].sub(pattern[1], text)
            (folder / 'native.c').write_text(mutated, encoding='utf-8')
            (folder / 'input.cappu').write_text(case['source'], encoding='utf-8')
            _, generated, _ = execute(name, folder, folder / 'native.c', case['source'], {'observe': 'observe'})
            try:
                reference.check(oracle, generated[0], generated[1])
                changed = False
            except protocol.ReferenceFailure:
                changed = True
            require(changed == (case['id'] in visible), f'{name}: mutation visibility {changed}, expected the opposite')
            result['controls'].append(name)
    for case in rejected:
        folder, outcome, _ = emit(case['id'], case['source'])
        require(outcome['stage'] in (3, 4), f"{case['id']}: must be rejected by the frontend: {outcome}")
        result['cases'].append(dict(id=case['id'], status='rejected', input_sha256=digest(folder / 'input.bin')))
    for name, source in (SCALE_PROBE, VOID_PROBE):
        folder, outcome, target = emit(name, source)
        require(outcome['stage'] == 0, f'{name}: emitter failed: {outcome}')
        _, generated, ref = execute(name, folder, target, source, {'observe': 'observe'})
        oracle = dict(id=name, source=source, events=[7], expected=dict(status='returned', value=None, **EMPTY_LEDGER))
        for stdout, stderr, code in (generated, ref):
            require(code == 0, f'{name}: exit {code}')
            reference.check(oracle, stdout, stderr)
        result['controls'].append(name)
    for name, body in TRAP_PROBES.items():
        source = PRELUDE + body
        folder, outcome, target = emit(name, source)
        require(outcome['stage'] == 0, f'{name}: emitter failed: {outcome}')
        _, generated, ref = execute(name, folder, target, source, {'observe': 'observe'})
        where = lambda text: re.findall(r':(\d+):(\d+): error\[(E[0-9]+)\]', text)
        events = lambda text: re.findall(r'observe\[([0-9]+)\]', text)
        require(ref[2] == 3 and len(where(ref[1])) == 1, f'{name}: reference did not trap once')
        require(generated[2] == 3 and where(generated[1]) == where(ref[1]) and events(generated[1]) == events(ref[1])
                and not generated[0].strip(), f'{name}: generated Trap differs from the reference')
        result['controls'].append(name)
    require(successful is not None, 'missing successful execution control')
    verify_c11.check_resource('resource-fuel', recorder.run([successful, '--fuel', '0'], expected=3, cwd=isolated, env=native_env))
    recorder.run([successful, '--fuel', 'bad'], expected=2, cwd=isolated, env=native_env)
    result['controls'] += ['generated-fuel', 'generated-usage']
    folder = root / 'owner-program'
    folder.mkdir()
    (folder / 'main.cappu').write_text(OWNER_CONTROL, encoding='utf-8')
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n',
                        encoding='utf-8')
    text = recorder.run([compiler, 'check', manifest], expected=1)
    require('error[E' in text, 'emitting from a Program instead of Cleanup must not type-check')
    result['controls'].append('owner-program')
    result.update(status='passed', resource_codegen_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', required=True, type=Path)
    p.add_argument('--cc')
    p.add_argument('--output', type=Path)
    p.add_argument('--timeout', type=float, default=900)
    args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error('--timeout must be positive')

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), resource_c11={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['resource_c11'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/resource-c11' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('resource-c11', run, tools=('cc',)),),
                                  complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"resource-c11 {report['status']}: {directory / 'report.json'}")
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())

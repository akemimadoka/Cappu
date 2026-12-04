"""Execute C emitted by Cappu's move-checked aggregate backend."""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_ir, verify_c11, verify_control_reference as reference, verify_scalar_reference as scalar
from compiler.verify_lexer import digest, position

DRIVER = ROOT / 'compiler/aggregate-driver/cappu.toml'
FIXTURES = ROOT / 'compiler/fixtures/aggregate-layout/c11.json'

def fixtures():
    data = scalar.decode(FIXTURES.read_text(encoding='utf-8'))
    verify_ir.require(type(data['schema']) is int and data['schema'] == 1 and data['component'] == 'aggregate-c11', 'wrong aggregate C11 fixture schema')
    verify_ir.require([c['id'] for c in data['cases']] == [f'C{i}' for i in [*range(563,572), *range(618,647)]], 'missing backend cases')
    old = [{**c, 'expected': c['expected']['outcome'], 'diagnostic': None} for c in scalar.fixtures() if c['group'] in {'N01','N03'}]
    old += [{**c, 'diagnostic': None} for c in reference.fixtures() if c['expected']['status'] != 'rejected']
    return verify_ir.fixtures() + old + data['cases']



def accept(recorder, compiler, cc, result):
    if struct.calcsize('P') != 8:
        import verify
        raise verify.Failure('unsupported_target', 'aggregate C11 requires a 64-bit host', incomplete=True)
    result.update(status='incomplete', aggregate_codegen_verified=False, native_user_programs_verified=False, cases=[])
    root = recorder.directory / 'aggregate-c11'
    root.mkdir()
    isolated = root / 'standalone'
    isolated.mkdir()
    suffix = '.exe' if os.name == 'nt' else ''
    emitter = root / ('emitter' + suffix)
    recorder.run([compiler, 'build', DRIVER, '-o', emitter, '--cc', cc], kind='native_build_failure')
    copied = isolated / emitter.name
    shutil.copy2(emitter, copied)
    result.update(emitter_sha256=digest(copied), emitter_c_sha256=digest(emitter.with_suffix('.c')))
    successful = None
    for case in fixtures():
        folder = root / case['id']
        folder.mkdir()
        source = folder / 'input.cappu'
        source.write_bytes(case['source'].encode('utf-8'))
        error = case['diagnostic']
        stage = (3 if error['phase'] == 1 else 4) if error else 0
        code = error['code'] if error else 0
        at = position(source.read_bytes(), error['byte_offset']) if error else None
        targets = []
        for mode in ('vm', 'native'):
            target = folder / (mode + '.c')
            command = [compiler, 'run', DRIVER] if mode == 'vm' else [copied]
            actual = recorder.run([*command, '--input', source, '--output', target, '--fuel', '50000000'],
                expected=10+stage if stage else 0, cwd=isolated,
                env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            verify_c11.check_driver(case['id'], actual, stage, code, at)
            verify_ir.require(target.exists() == (stage == 0), 'wrong generated output presence')
            targets.append(target)
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source),
                   directory=folder.relative_to(recorder.directory).as_posix())
        result['cases'].append(row)
        if not stage:
            verify_ir.require(targets[0].read_bytes() == targets[1].read_bytes(), 'VM/native generated C differs')
            binary = folder / ('program' + suffix)
            recorder.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', targets[1], '-o', binary],
                         kind='generated_c_build_failure')
            standalone = isolated / (case['id'] + suffix)
            shutil.copy2(binary, standalone)
            exit_code = 3 if case['expected']['status'] in {'trapped','resource'} else 0
            options = ['--fuel','20'] if case['expected']['status'] == 'resource' else []
            reference.check(case, recorder.run([standalone,*options], expected=exit_code, cwd=isolated,
                env={**os.environ, 'PATH': ''}, kind='generated_execution_failure'))
            if case['id'] == 'C561':
                seed = recorder.run([compiler, 'run', source], expected=2, kind='reference_scope_mismatch')
                reference.check({**case,'expected':{'status':'rejected','code':'E0002'}},seed)
                verify_ir.require('error[E0002]' in seed and 'non-Copy replacement requires owned storage summaries' in seed, 'changed seed replacement boundary')
                row['seed_scope'] = 'unsupported-owned-storage-summaries'
            else:
                reference.check(case, recorder.run([compiler, 'run', source,*options], expected=exit_code,
                    kind='reference_execution_failure'))
            row.update(c_sha256=digest(targets[1]), binary_sha256=digest(standalone))
            if successful is None and case['expected']['status'] == 'returned': successful = standalone
        else:
            reference.check(case, recorder.run([compiler,'check',source],expected=1,kind='reference_rejection_mismatch'))
        row['status'] = 'passed'
    result['controls'] = []
    verify_ir.require(successful is not None, 'missing successful execution control')
    good = successful
    verify_c11.check_resource('aggregate-fuel', recorder.run([good, '--fuel', '0'], expected=3, cwd=isolated, env={**os.environ, 'PATH': ''}))
    recorder.run([good, '--fuel', 'bad'], expected=2, cwd=isolated, env={**os.environ, 'PATH': ''})
    result['controls'].extend(['generated-fuel', 'generated-usage'])
    huge = 'struct T0{a:u8}' + ''.join(f'struct T{i}{{a:T{i-1},b:T{i-1}}}' for i in range(1,64)) + 'fn main(){}'
    controls = [('oversized-object', huge.encode('ascii'),5,6,position(huge.encode('ascii'),0)),
                ('missing-input',None,1,2,None),
                ('read-allocation',b'fn main(){}',1,4,None),
                ('missing-main', b'fn f(){}',5,1,position(b'fn f(){}',0)),
                ('main-parameters', b'fn main(x:i32){}',5,2,position(b'fn main(x:i32){}',3)),
                ('invalid-utf8',bytes([255]),2,1,position(bytes([255]),0)),
                ('syntax-error',b'fn main( {',3,35,position(b'fn main( {',9)),
                ('existing-output',b'fn main(){}',6,2,None)]
    for name, data, stage, code, at in controls:
        folder = root / name
        folder.mkdir()
        source = folder / 'input.cappu'
        if data is not None: source.write_bytes(data)
        for mode in ('vm','native'):
            target = folder / (mode+'.c')
            if name == 'existing-output': target.write_bytes(b'preserved')
            command = [compiler,'run',DRIVER] if mode == 'vm' else [copied]
            extra = ['--heap-budget','0'] if name == 'read-allocation' else []
            actual = recorder.run([*command,'--input',source,'--output',target,'--fuel','50000000',*extra], expected=10+stage, cwd=isolated, env={**os.environ,'PATH':''} if mode == 'native' else None)
            verify_c11.check_driver(name,actual,stage,code,at)
            verify_ir.require(target.read_bytes() == b'preserved' if name == 'existing-output' else not target.exists(), 'failed emitter wrote output')
        result['controls'].append(name)
    for owner in ('typed::ResolvedTypes','typed::Program','moves::Program'):
        folder = root / ('owner-'+owner.replace('::','-'))
        folder.mkdir()
        source = folder / 'main.cappu'
        source.write_text('import compiler::typed as typed;import compiler::moves as moves;import compiler::c11_aggregate as c11;fn bad(p:'+owner+'){let _=c11::emit(&p);}fn main(){}',encoding='utf-8')
        manifest = folder / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps((ROOT/'compiler/cappu.toml').as_posix())+'\n',encoding='utf-8')
        target = folder / ('must-not-exist'+suffix)
        for command in ([compiler,'check',manifest],[compiler,'build',manifest,'-o',target,'--cc',cc]):
            actual = recorder.run(command,expected=1)
            verify_ir.require('E2001' in actual and 'ir::Program' in actual,'unchecked owner entered backend')
            verify_ir.require(not target.exists() and not target.with_suffix('.c').exists(),'unchecked owner produced target')
        result['controls'].append(owner)
    result.update(status='passed', aggregate_codegen_verified=True, native_user_programs_verified=True)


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
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), aggregate_ir_manifest_sha256=digest(verify_ir.FIXTURES), aggregate_c11_manifest_sha256=digest(FIXTURES), aggregate_c11={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['aggregate_c11'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT/'build/aggregate-c11'/uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('aggregate-c11', run, tools=('cc',)),), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f'verification[incomplete]: {error}', file=sys.stderr)
        return 2
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"Aggregate C11 {report['status']} (scoped): {directory/'report.json'}", flush=True)
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]

if __name__ == '__main__':
    raise SystemExit(main())

"""Check Copy/custom-destructor definition exclusion in the joint F0 frontend."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest

FIXTURES = ROOT / 'compiler/fixtures/variants/copy-destructor.json'


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(data['schema'] == 1 and data['component'] == 'copy-destructor'
            and data['scope'] == 'definition-time-copy-destructor-exclusion', 'wrong Copy/destructor scope')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'C{i}' for i in range(4400, 4413)], 'wrong Copy/destructor registry')
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
    return rows


def driver(factory):
    require(factory in {'model', 'checked'}, 'unknown Copy/destructor owner')
    module = 'resource_model' if factory == 'model' else 'resource_flow'
    factory_call = 'r::analyze(s,64,&grants)' if factory == 'checked' else 'r::analyze(s)'
    grants = 'let grants=vec_new::<r::Grant>();' if factory == 'checked' else ''
    return ('''import compiler::MODULE as r;import compiler::source as text;
type Out = {phase:u8,code:u8,at:usize,destructors:usize,copyable:bool};
fn out(phase:u8,code:u8,at:usize)->Out{return Out{phase:phase,code:code,at:at,destructors:0,copyable:false};}
fn main()->Out{let mut bytes=vec_new::<u8>();if io_read_input(&mut bytes)!=0{return out(255,255,0);}
match text::from_bytes(bytes){Err(_)=>{return out(255,254,0);},Ok(s)=>{GRANTS
match FACTORY{Err(e)=>{return out(e.phase,e.code,e.position.byte_offset);},Ok(p)=>{
return Out{phase:0,code:0,at:0,destructors:r::destructor_count(&p),copyable:r::type_info(&p,7).copyable};}};}};}
''').replace('MODULE', module).replace('GRANTS', grants).replace('FACTORY', factory_call)


def check(case, raw):
    value = protocol.decode(raw)
    require(protocol.exact(value, protocol.returned(case['expected'])), case['id'] + ' Copy/destructor verdict differs: ' + raw)


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', definition_exclusion_verified=False, user_execution_verified=False, cases=[])
    root = recorder.directory / 'copy-destructor'; root.mkdir()
    sources = {}
    for c in fixtures():
        folder = root / c['id']; folder.mkdir()
        source = folder / 'main.cappu'; source.write_bytes(c['source'].encode())
        manifest = folder / 'cappu.toml'; manifest.write_text('[modules]\nmain="main.cappu"\n', encoding='utf8')
        output = recorder.run([compiler, 'check', manifest], expected=c['stage0_exit'])
        if c['stage0_exit'] == 1:
            require('a class with a destructor cannot be Copy' in output, 'wrong Stage 0 Copy/destructor rejection')
        elif c['stage0_exit'] == 2:
            require('E0002' in output and 'Copy for a field-less class' in output, 'wrong Stage 0 zero-storage boundary')
        sources[c['id']] = source
    for factory in ('model', 'checked'):
        project = root / factory; project.mkdir()
        (project / 'main.cappu').write_text(driver(factory), encoding='utf8')
        manifest = project / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf8')
        binary = project / ('query.exe' if os.name == 'nt' else 'query')
        recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
        isolated = project / 'standalone'; isolated.mkdir(); native = isolated / binary.name; binary.replace(native)
        result[factory + '_binary_sha256'] = digest(native)
        for c in fixtures():
            for mode, cmd in [('vm', [compiler, 'run', manifest]), ('native', [native])]:
                check(c, recorder.run([*cmd, '--input', sources[c['id']], '--fuel', '50000000'], cwd=isolated,
                                      env={**os.environ, 'PATH': ''} if mode == 'native' else None))
            result['cases'].append(dict(id=c['id'], factory=factory, status='passed'))
    result.update(status='passed', definition_exclusion_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', required=True, type=Path); parser.add_argument('--cc'); parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), copy_destructor={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['copy_destructor'])
    previous = os.environ.get('CC')
    try:
        if args.cc:
            os.environ['CC'] = args.cc
        report = verify.run_gates((args.output or ROOT / 'build/copy-destructor' / uuid.uuid4().hex).resolve(), 600,
            gates=(verify.Gate('copy-destructor', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Copy/destructor definitions', report['status'], '(scoped)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

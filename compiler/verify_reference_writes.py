"""Direct exclusive parameter writes: body types only, never checked execution."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/write-types.json'


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_writes_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-write-types-only', 'wrong write type scope')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'C{i}' for i in range(5040, 5061)], 'missing write type cases')
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen write source changed')
    return rows


def driver(explicit=False):
    read = 'return r::analyze_reference_types(s,64);'
    if explicit:
        read = ('match m::analyze_reference_types(s){Err(e)=>{return result::err::<r::BodyTypes,r::Diagnostic>('
                'r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},'
                'Ok(p)=>{return r::check_reference_types(p,64);},};')
    return '''import compiler::resource_typed as r;import compiler::resource_model as m;
import compiler::source as text;import std::result as result;
type Output={phase:u8,code:u8,at:usize,writes:usize,targets:usize,target_kind:u8,target_type:usize,value_type:usize};
fn empty(phase:u8,code:u8,at:usize)->Output{return Output{phase:phase,code:code,at:at,writes:0,targets:0,target_kind:0,target_type:0,value_type:0};}
fn read(s:text::Source)->result::Result<r::BodyTypes,r::Diagnostic>{''' + read + '''}
fn main()->Output{let mut bytes=vec_new::<u8>();let _=io_read_input(&mut bytes);
match text::from_bytes(bytes){Err(_)=>{return empty(255,255,0);},Ok(s)=>{match read(s){
Err(e)=>{return empty(e.phase,e.code,e.position.byte_offset);},Ok(p)=>{
let mut out=empty(0,0,0);out.targets=r::target_count(&p);let mut i=0usize;
while i<r::statement_count(&p){let s=r::statement(&p,i);if s.kind==9{match s.then_block{
Some(target)=>{match s.item{Some(value)=>{let t=r::node(&p,target);let v=r::node(&p,value);
out.writes=out.writes+1;out.target_kind=t.kind;out.target_type=t.type_id;out.value_type=v.type_id;},None=>{return empty(255,254,0);}};},
None=>{return empty(255,254,0);}};}i=i+1;}return out;
}};}};}
'''


def check(case, output):
    require(protocol.exact(protocol.decode(output), protocol.returned(case['expected'])),
            case['id'] + ': write binding/type oracle differs')


def accept(recorder, compiler, cc, result):
    from compiler.verify_reference_body import guard_driver
    rows = fixtures()
    result.update(status='incomplete', reference_write_types_verified=False,
                  reference_borrowing_verified=False, user_codegen_verified=False, cases=[], guards=[])
    root = recorder.directory / 'reference-writes'; root.mkdir()
    isolated = root / 'standalone'; isolated.mkdir()
    for case in rows:
        path = root / (case['id'] + '.cappu'); path.write_bytes(case['source'].encode())
        expected_error = case['stage0_error']
        output = recorder.run([compiler, 'check', path], expected=case.get('stage0_exit', 1 if expected_error else 0))
        if expected_error:
            require('error[' + expected_error + ']' in output, case['id'] + ': Stage 0 rejection changed')
    for name, code in [('direct', driver()), ('explicit', driver(True)), ('guard', guard_driver())]:
        folder = root / name; folder.mkdir()
        (folder / 'main.cappu').write_text(code, encoding='utf-8')
        manifest = folder / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                            + json.dumps(COMPILER_MANIFEST.as_posix()) + '\nstd='
                            + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
        binary = folder / ('query.exe' if os.name == 'nt' else 'query')
        recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
        copied = isolated / (name + binary.suffix); shutil.copy2(binary, copied)
        cases = rows if name != 'guard' else [c for c in rows if c['expected']['phase'] == 0 and '&' in c['source']]
        outputs = vm_queries(recorder, compiler, manifest, isolated, [
            ['--input', root / (c['id'] + '.cappu'), '--fuel', '50000000'] for c in cases
        ])
        for case, vm in zip(cases, outputs):
            native = recorder.run([copied, '--input', root / (case['id'] + '.cappu'), '--fuel', '50000000'],
                                  cwd=isolated, env={**os.environ, 'PATH': ''})
            for output in (vm, native):
                if name == 'guard':
                    require(protocol.exact(protocol.decode(output), protocol.returned(
                        dict(phase=6, code=10, at=case['source'].index('&')))), case['id'] + ': unchecked write upgraded to Prepared')
                else:
                    check(case, output)
            require(protocol.exact(protocol.decode(vm), protocol.decode(native)), case['id'] + ': VM/native write types differ')
            if name == 'guard':
                result['guards'].append(case['id'])
    result['cases'] = [dict(id=c['id'], status='passed', source_sha256=c['source_sha256']) for c in rows]
    result.update(status='passed', reference_write_types_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', type=Path, required=True)
    p.add_argument('--cc')
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args(argv)
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), reference_writes={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_writes'])
    previous = os.environ.get('CC')
    try:
        if args.cc:
            os.environ['CC'] = args.cc
        report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-writes', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('reference-writes ' + report['status'] + ' (body types only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

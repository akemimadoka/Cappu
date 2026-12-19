"""Resolve G5 type heads and arity through a read-only Cappu owner."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

FIXTURES = Path(__file__).parent / 'fixtures/generics/type-names.json'
FIELDS = tuple(f'h{i}' for i in range(16))


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('type_names_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('scope') == 'f0-type-names', 'wrong type name scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'TN-{i:02d}' for i in range(1, 19)], 'missing name cases')
    return cases


def driver():
    fields = ','.join(n + ':Row' for n in FIELDS)
    blanks = ','.join(n + ':blank()' for n in FIELDS)
    set_row = 'else '.join(f'if i=={i}{{o.rows.{n}=row;}}' for i,n in enumerate(FIELDS))
    return ('import compiler::type_names as names;import compiler::source as text;'
            'type Row={kind:u8,identity:usize,mode:u8,arity:usize,declaration_kind:u8};'
            f'type Rows={{{fields}}};'
            'type Output={failed:Option<names::Diagnostic>,count:usize,overflow:bool,rows:Rows};'
            'fn blank()->Row{return Row{kind:0,identity:0,mode:0,arity:0,declaration_kind:0};}'
            'fn main()->Output{let mut b=vec_new::<u8>();'
            f'let mut o=Output{{failed:None,count:0,overflow:false,rows:Rows{{{blanks}}}}};'
            'if io_read_input(&mut b)!=0{return o;}'
            'match text::from_bytes(b){Err(_)=>{},Ok(source)=>{match names::resolve(source){'
            'Err(e)=>{o.failed=Some(e);},Ok(p)=>{o.count=names::count(&p);let mut i=0usize;'
            'while i<names::count(&p){let h=names::binding(&p,i);let s=names::syntax(&p,i);let mut k=0u8;'
            'if h.kind==2{k=names::declaration(&p,h.identity).kind;}'
            'let row=Row{kind:h.kind,identity:h.identity,mode:s.mode,arity:s.arguments.count,declaration_kind:k};'
            + set_row + 'else{o.overflow=true;return o;}i=i+1;}},};},};return o;}')


def expected(case):
    e = case['expected']
    empty = dict(kind=0, identity=0, mode=0, arity=0, declaration_kind=0)
    rows = e.get('heads', [])
    require(len(rows) <= 16, 'observer capacity exceeded')
    failure = {'None': True}
    if 'error' in e:
        f = e['error']
        offset = sum(len(line) + 1 for line in case['source'].encode().split(b'\n')[:f['line']-1]) + f['column'] - 1
        failure = {'Some': dict(phase=f['phase'], code=f['code'],
                               position=dict(byte_offset=offset, line=f['line'], column=f['column']))}
    return protocol.returned(dict(failed=failure, count=len(rows), overflow=False,
                                  rows={n: rows[i] if i < len(rows) else empty for i,n in enumerate(FIELDS)}))


def check(case, output):
    require(protocol.exact(protocol.decode(output), expected(case)), case['id'] + ': wrong binding or diagnostic')


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', name_binding_verified=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'type-names'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    folder = root / 'query'
    folder.mkdir()
    (folder / 'main.cappu').write_text(driver(), encoding='utf-8')
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix())
                        + '\nstd=' + json.dumps((COMPILER_MANIFEST.parent.parent / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
    binary = folder / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    cases = fixtures()
    inputs = []
    for case in cases:
        path = root / (case['id'] + '.cappu')
        path.write_bytes(case['source'].encode())
        inputs.append(path)
        s = case['stage0']
        out = recorder.run([compiler, 'check', path], expected=0 if s['status']=='ok' else 1, kind='decision_mismatch')
        if s['status']!='ok':
            require(re.findall(r'error\[(E[0-9]+)\]', out) == [s['code']], case['id'] + ': Stage 0 diagnostic changed')
    vm = vm_queries(recorder, compiler, manifest, standalone,
                    [['--input', path, '--fuel', '50000000'] for path in inputs])
    for case, path, output in zip(cases, inputs, vm):
        check(case, output)
        check(case, recorder.run([copied, '--input', path, '--fuel', '50000000'],
                                 cwd=standalone, env={**os.environ, 'PATH':''}))
        result['cases'].append(dict(id=case['id'], status='passed', source_sha256=digest(path)))
    result.update(status='passed', name_binding_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args=p.parse_args(argv)
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing','Stage 0 missing',incomplete=True)
        ctx.report['type_names']={}
        accept(ctx.recorder,compiler,ctx.cc,ctx.report['type_names'])
    report=verify.run_gates(args.output.resolve(),gates=(verify.Gate('type-names',run,tools=('cc',)),),complete_acceptance=False)
    print('type-names '+report['status']+' (name binding only)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())

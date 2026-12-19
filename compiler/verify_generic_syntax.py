"""Check F0 generic syntax (F04 G1) against Stage 0; no generic typing or execution proof."""
import argparse
import json
import os
from pathlib import Path
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/generics/syntax.json'
IDS = [f'G1-{i:02d}' for i in range(1, 28)]
# Stage 0 exits 2 for an unsupported feature and 1 for every other rejection.
EXIT = {'E0002': 2}


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('generic_syntax_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('scope') == 'f0-generic-syntax', 'wrong generic syntax scope')
    cases = data['cases']
    require([c['id'] for c in cases] == IDS, 'missing generic syntax cases')
    for c in cases:
        s, f = c['stage0'], c['f0']
        require(set(f) == {'code', 'line', 'column'}, f"{c['id']}: wrong F0 expectation shape")
        if s['status'] == 'ok':
            require(set(s) == {'status'} and f['code'] == 10 and 'resource' in c,
                    f"{c['id']}: an accepted program must be the scalar boundary with a resource expectation")
            r = c['resource']
            require(r is None or (set(r) == {'code', 'line', 'column'} and r['code'] == 10),
                    f"{c['id']}: wrong resource expectation shape")
        else:
            require(set(s) == {'status', 'code', 'line', 'column'} and (s['line'], s['column']) == (f['line'], f['column']),
                    f"{c['id']}: F0 and Stage 0 positions must agree")
    return cases


def driver():
    return """import compiler::types as types;
import compiler::resource_types as rt;
import compiler::parser as parser;
import compiler::source as text;
type Template={name:usize,parameters:parser::Range,field_count:usize,first:Option<usize>,second:Option<usize>,third:Option<usize>,fourth:Option<usize>};
type Templates={count:usize,overflow:bool,first:Template,second:Template,third:Template,fourth:Template};
fn blank()->Template{return Template{name:0,parameters:parser::Range{start:0,count:0},field_count:0,first:None,second:None,third:None,fourth:None};}
type Applied={name:usize,start:usize,end:usize,mode:u8,slice:bool,count:usize,first:usize,first_mode:u8,second:usize,second_mode:u8};
type Applications={count:usize,overflow:bool,first:Applied,second:Applied,third:Applied,fourth:Applied};
fn empty_app()->Applied{return Applied{name:0,start:0,end:0,mode:0,slice:false,count:0,first:0,first_mode:0,second:0,second_mode:0};}
type Output={applications:Applications,plain:Option<types::Diagnostic>,resource:Option<rt::Diagnostic>,templates:Templates};
fn main()->Output{
    let mut b=vec_new::<u8>();let mut c=vec_new::<u8>();let mut d=vec_new::<u8>();
    let mut o=Output{applications:Applications{count:0,overflow:false,first:empty_app(),second:empty_app(),third:empty_app(),fourth:empty_app()},plain:None,resource:None,templates:Templates{count:0,overflow:false,first:blank(),second:blank(),third:blank(),fourth:blank()}};
    if io_read_input(&mut b)!=0{return o;}
    let mut i=0usize;
    while i<vec_len(&b){
        match vec_try_push(&mut c,vec_get_copy(&b,i)){None=>{},Some(_)=>{return o;},};
        match vec_try_push(&mut d,vec_get_copy(&b,i)){None=>{},Some(_)=>{return o;},};i=i+1;
    }
    match text::from_bytes(b){Err(_)=>{},Ok(s)=>{match types::analyze(s,64){Err(e)=>{o.plain=Some(e);},Ok(_)=>{},};},};
    match text::from_bytes(c){Err(_)=>{},Ok(s)=>{match rt::analyze(s){Err(e)=>{o.resource=Some(e);},Ok(_)=>{},};},};
    match text::from_bytes(d){Err(_)=>{},Ok(s)=>{match parser::parse(&s){
        Err(_)=>{},Ok(ast)=>{
            i=0;
            while i<parser::aggregate_count(&ast){
                let a=parser::aggregate(&ast,i);
                let mut t=blank();t.name=a.name.start;t.parameters=a.type_parameters;t.field_count=a.fields.count;
                let mut j=0usize;
                while j<a.fields.count{
                    let f=parser::field(&ast,a.fields.start+j);
                    let owner=parser::type_parameter_at(&s,&ast,f.type_name);
                    if j==0{t.first=owner;}else if j==1{t.second=owner;}else if j==2{t.third=owner;}else if j==3{t.fourth=owner;}else{o.templates.overflow=true;return o;}
                    j=j+1;
                }
                if i==0{o.templates.first=t;}else if i==1{o.templates.second=t;}else if i==2{o.templates.third=t;}else if i==3{o.templates.fourth=t;}else{o.templates.overflow=true;return o;}i=i+1;o.templates.count=i;
            }
            i=0;
            while i<parser::type_syntax_count(&ast){
                let ty=parser::type_syntax(&ast,i);
                if ty.arguments.count!=0{
                    let mut a=empty_app();a.name=ty.name.start;a.start=ty.start;a.end=ty.end;a.mode=ty.mode;a.slice=ty.slice;a.count=ty.arguments.count;
                    let mut j=0usize;
                    while j<ty.arguments.count{
                        let child=parser::type_syntax(&ast,parser::type_syntax_argument(&ast,ty.arguments.start+j));
                        if j==0{a.first=child.name.start;a.first_mode=child.mode;}
                        else if j==1{a.second=child.name.start;a.second_mode=child.mode;}
                        else{o.applications.overflow=true;return o;}
                        j=j+1;
                    }
                    let k=o.applications.count;
                    if k==0{o.applications.first=a;}else if k==1{o.applications.second=a;}else if k==2{o.applications.third=a;}else if k==3{o.applications.fourth=a;}else{o.applications.overflow=true;return o;}
                    o.applications.count=k+1;
                }
                i=i+1;
            }
        },
    };},};
    return o;
}"""


def position_of(source, e):
    start = 0
    for _ in range(e['line'] - 1):
        start = source.index(b'\n', start) + 1
    return dict(byte_offset=start + e['column'] - 1, line=e['line'], column=e['column'])


def template_output(case):
    names = ('first', 'second', 'third', 'fourth')
    rows = case.get('templates', [])
    require(len(rows) <= 4, 'template observer capacity exceeded')
    value = dict(count=len(rows), overflow=False)
    for i, name in enumerate(names):
        row = rows[i] if i < len(rows) else dict(name=0, parameters=dict(start=0, count=0), fields=[])
        require(len(row['fields']) <= 4, 'field observer capacity exceeded')
        value[name] = dict(name=row['name'], parameters=row['parameters'], field_count=len(row['fields']),
                           **{n: row['fields'][j] if j < len(row['fields']) else {'None': True} for j, n in enumerate(names)})
    return value


def application_output(case):
    names = ('first', 'second', 'third', 'fourth')
    rows = case.get('applications', [])
    require(len(rows) <= 4, 'application observer capacity exceeded')
    blank = dict(name=0, start=0, end=0, mode=0, slice=False, count=0, first=0, first_mode=0, second=0, second_mode=0)
    return dict(count=len(rows), overflow=case.get('application_overflow', False),
                **{name: rows[i] if i < len(rows) else blank for i, name in enumerate(names)})


def check(case, output):
    f = case['f0']
    source = case['source'].encode()

    def diagnostic(phase, e):
        if e is None:
            return {'None': True}
        return {'Some': dict(phase=0 if e['code'] == 3 else phase, code=e['code'], position=position_of(source, e))}
    value = dict(applications=application_output(case), plain=diagnostic(1, f), resource=diagnostic(2, case.get('resource', f)), templates=template_output(case))
    require(protocol.exact(protocol.decode(output), protocol.returned(value)), f"{case['id']}: wrong F0 generic diagnostic")


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', generic_syntax_verified=False, cases=[])
    root = recorder.directory / 'generic-syntax'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    folder = root / 'driver'
    folder.mkdir()
    (folder / 'main.cappu').write_text(driver(), encoding='utf-8')
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix())
                        + '\nstd=' + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
    binary = folder / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    checked = []
    for case in fixtures():
        source = root / (case['id'] + '.cappu')
        source.write_bytes(case['source'].encode())
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        s = case['stage0']
        if s['status'] == 'ok':
            recorder.run([compiler, 'check', source], kind='decision_mismatch')
        else:
            out = recorder.run([compiler, 'check', source], expected=EXIT.get(s['code'], 1), kind='decision_mismatch')
            require(f"{source.name}:{s['line']}:{s['column']}: error[{s['code']}]" in out,
                    f"{case['id']}: Stage 0 did not report {s['code']} at {s['line']}:{s['column']}")
        checked.append((case, source, row))
    queries = [['--input', source, '--fuel', '50000000'] for _, source, _ in checked]
    vm = vm_queries(recorder, compiler, manifest, standalone, queries)
    for i, (case, source, row) in enumerate(checked):
        check(case, vm[i])
        check(case, recorder.run([copied, '--input', source, '--fuel', '50000000'], cwd=standalone,
                                 env={**os.environ, 'PATH': ''}))
        row['status'] = 'passed'
    result.update(status='passed', generic_syntax_verified=True, generic_typing=False)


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
        ctx.report.update(compiler_sha256=digest(compiler), generic_syntax={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['generic_syntax'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('generic-syntax', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('generic-syntax ' + report['status'] + ' (syntax boundary only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

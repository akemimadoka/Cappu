"""Check instance constructor bindings and source-order initializer identities."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

FIXTURES = Path(__file__).parent / 'fixtures/generics/constructors.json'


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('type_constructors_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('scope') == 'f0-type-constructors', 'wrong constructor scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'TC-{i:02d}' for i in range(1, 24)], 'missing constructor cases')
    return cases


def driver():
    return """import compiler::type_instances as model;import compiler::source as text;
type Entry={field:usize,name:usize,value:usize,kind:u8,identity:usize,fields:usize,arguments:usize};
type View={start:usize,end:usize,kind:u8,identity:usize,fields:usize,arguments:usize,constructors:usize,function_apps:usize,function_args:usize,count:usize,overflow:bool,ordered:bool,parent:usize,e0:Entry,e1:Entry,e2:Entry,e3:Entry};
type Output={found:bool,failed:Option<model::Diagnostic>,view:View};
fn zero()->Entry{return Entry{field:0,name:0,value:0,kind:0,identity:0,fields:0,arguments:0};}
fn main()->Output{
    let z=zero();let mut o=Output{found:false,failed:None,view:View{start:0,end:0,kind:0,identity:0,fields:0,arguments:0,constructors:0,function_apps:0,function_args:0,count:0,overflow:false,ordered:false,parent:0,e0:z,e1:z,e2:z,e3:z}};
    let mut b=vec_new::<u8>();if io_read_input(&mut b)!=0 || vec_len(&b)<8{return o;}
    let mut at=0usize;let mut scale=1usize;let mut i=0usize;while i<8{at=at+(vec_get_copy(&b,i) as usize)*scale;if i<7{scale=scale*256;}i=i+1;}
    let mut raw=vec_new::<u8>();while i<vec_len(&b){match vec_try_push(&mut raw,vec_get_copy(&b,i)){None=>{},Some(_)=>{return o;},};i=i+1;}
    match text::from_bytes(raw){Err(_)=>{},Ok(s)=>{match model::analyze(s){Err(e)=>{o.failed=Some(e);},Ok(p)=>{
        i=0;while i<model::constructor_count(&p){let c=model::constructor(&p,i);let s=model::syntax(&p,c.syntax);
            if s.name.start==at{let t=model::type_info(&p,c.type_id);let mut v=o.view;
                v.start=s.start;v.end=s.end;v.kind=t.kind;v.identity=t.identity;v.fields=t.fields.count;v.arguments=t.arguments.count;v.constructors=model::constructor_count(&p);v.function_apps=model::function_application_count(&p);v.function_args=model::function_argument_count(&p);v.count=c.initializers.count;v.overflow=v.count>4;v.ordered=true;v.parent=model::expression_origin(&p,c.expression).start;
                let mut j=0usize;let mut previous=0usize;
                while j<c.initializers.count{let init=model::initializer(&p,c.initializers.start+j);let name=model::initializer_name(&p,c.initializers.start+j).start;
                    if init.field<t.fields.start || init.field>=t.fields.start+t.fields.count{v.overflow=true;}
                    else{let ty=model::type_info(&p,model::field(&p,init.field).type_id);let value=model::expression_origin(&p,init.value).start;
                        let e=Entry{field:init.field-t.fields.start,name:name,value:value,kind:ty.kind,identity:ty.identity,fields:ty.fields.count,arguments:ty.arguments.count};
                        if init.value>=c.expression || (j!=0 && name<previous){v.ordered=false;}previous=name;
                        if j==0{v.e0=e;}else if j==1{v.e1=e;}else if j==2{v.e2=e;}else if j==3{v.e3=e;}
                    }j=j+1;
                }
                o.found=true;o.view=v;return o;
            }i=i+1;
        }
    },};},};return o;
}"""


def expected(case):
    zero=dict(field=0,name=0,value=0,kind=0,identity=0,fields=0,arguments=0)
    blank=dict(start=0,end=0,kind=0,identity=0,fields=0,arguments=0,constructors=0,function_apps=0,function_args=0,count=0,overflow=False,ordered=False,parent=0,**{f'e{i}':dict(zero) for i in range(4)})
    e=case['expected']
    if 'error' in e:
        f=e['error'];offset=sum(len(x)+1 for x in case['source'].encode().split(b'\n')[:f['line']-1])+f['column']-1
        return protocol.returned(dict(found=False,failed={'Some':dict(phase=f['phase'],code=f['code'],position=dict(byte_offset=offset,line=f['line'],column=f['column']))},view=blank))
    entries=e['entries'];require(len(entries)<=4,'observer capacity exceeded')
    view=dict(blank,**{k:value for k,value in e.items() if k!='entries'})
    view.update(count=len(entries),ordered=True,parent=case['probe'])
    for i,row in enumerate(entries):view[f'e{i}']=dict(row)
    return protocol.returned(dict(found=True,failed={'None':True},view=view))


def check(case, output):
    require(protocol.exact(protocol.decode(output),expected(case)),case['id']+': wrong constructor binding, field, origin or diagnostic')



def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', constructor_bindings_verified=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'type-constructors'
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
        payload=path.with_suffix('.bin')
        payload.write_bytes(case['probe'].to_bytes(8,'little')+case['source'].encode())
        inputs.append(payload)
        s = case['stage0']
        out = recorder.run([compiler, 'check', path], expected=s.get('exit',0 if s['status']=='ok' else 1), kind='decision_mismatch')
        if s['status']!='ok':
            require(re.findall(r'error\[(E[0-9]+)\]', out) == [s['code']], case['id'] + ': Stage 0 diagnostic changed')
    vm = vm_queries(recorder, compiler, manifest, standalone,
                    [['--input', path, '--fuel', '50000000'] for path in inputs])
    for case, path, output in zip(cases, inputs, vm):
        check(case, output)
        check(case, recorder.run([copied, '--input', path, '--fuel', '50000000'],
                                 cwd=standalone, env={**os.environ, 'PATH':''}))
        result['cases'].append(dict(id=case['id'], status='passed', input_sha256=digest(path)))
    result.update(status='passed', constructor_bindings_verified=True)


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
        ctx.report['type_constructors']={}
        accept(ctx.recorder,compiler,ctx.cc,ctx.report['type_constructors'])
    report=verify.run_gates(args.output.resolve(),gates=(verify.Gate('type-constructors',run,tools=('cc',)),),complete_acceptance=False)
    print('type-constructors '+report['status']+' (constructor bindings only)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())

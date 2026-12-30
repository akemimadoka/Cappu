"""Check canonical local data identities and substituted fields."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

FIXTURES = Path(__file__).parent / 'fixtures/generics/type-instances.json'


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('type_instances_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('scope') == 'f0-type-instances', 'wrong type instance scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'TI-{i:02d}' for i in range(1, 34)], 'missing instance cases')
    return cases


def driver():
    return """import compiler::type_instances as model;import compiler::source as text;
type View={found:bool,equal:bool,left_kind:u8,right_kind:u8,left_identity:usize,right_identity:usize,left_fields:usize,right_fields:usize,left_arguments:usize,right_arguments:usize,first_equal_right:bool,first_two_equal:bool,argument_equal_right:bool};
type Output={failed:Option<model::Diagnostic>,type_count:usize,view:View};
fn offset(b:&Vec<u8>,start:usize)->usize{let mut out=0usize;let mut scale=1usize;let mut i=0usize;while i<8{out=out+(vec_get_copy(b,start+i) as usize)*scale;if i<7{scale=scale*256;}i=i+1;}return out;}
fn main()->Output{
    let mut b=vec_new::<u8>();let blank=View{found:false,equal:false,left_kind:0,right_kind:0,left_identity:0,right_identity:0,left_fields:0,right_fields:0,left_arguments:0,right_arguments:0,first_equal_right:false,first_two_equal:false,argument_equal_right:false};
    let mut o=Output{failed:None,type_count:0,view:blank};if io_read_input(&mut b)!=0 || vec_len(&b)<16{return o;}
    let left=offset(&b,0);let right=offset(&b,8);let mut raw=vec_new::<u8>();let mut i=16usize;
    while i<vec_len(&b){match vec_try_push(&mut raw,vec_get_copy(&b,i)){None=>{},Some(_)=>{return o;},};i=i+1;}
    match text::from_bytes(raw){Err(_)=>{},Ok(s)=>{match model::analyze(s){Err(e)=>{o.failed=Some(e);},Ok(p)=>{
        let mut l:Option<usize>=None;let mut r:Option<usize>=None;i=0;
        while i<model::syntax_count(&p){let at=model::syntax(&p,i).name.start;if at==left{l=Some(model::syntax_type(&p,i));}if at==right{r=Some(model::syntax_type(&p,i));}i=i+1;}
        o.type_count=model::count(&p);match l{None=>{},Some(a)=>{match r{None=>{},Some(b)=>{
            let x=model::type_info(&p,a);let y=model::type_info(&p,b);let mut v=blank;
            v.found=true;v.equal=a==b;v.left_kind=x.kind;v.right_kind=y.kind;v.left_identity=x.identity;v.right_identity=y.identity;v.left_fields=x.fields.count;v.right_fields=y.fields.count;v.left_arguments=x.arguments.count;v.right_arguments=y.arguments.count;
            if x.fields.count!=0{v.first_equal_right=model::field(&p,x.fields.start).type_id==b;if x.fields.count>=2{v.first_two_equal=model::field(&p,x.fields.start).type_id==model::field(&p,x.fields.start+1).type_id;}}
            if x.arguments.count!=0{v.argument_equal_right=model::argument(&p,x.arguments.start)==b;}o.view=v;
        },};},};
    },};},};return o;
}"""


def expected(case, type_count=None):
    if type_count is None:
        type_count = case.get('min_types', 6)
    blank=dict(found=False,equal=False,left_kind=0,right_kind=0,left_identity=0,right_identity=0,left_fields=0,right_fields=0,left_arguments=0,right_arguments=0,first_equal_right=False,first_two_equal=False,argument_equal_right=False)
    e=case['expected']
    if 'error' in e:
        f=e['error'];offset=sum(len(x)+1 for x in case['source'].encode().split(b'\n')[:f['line']-1])+f['column']-1
        return protocol.returned(dict(failed={'Some':dict(phase=f['phase'],code=f['code'],position=dict(byte_offset=offset,line=f['line'],column=f['column']))},type_count=0,view=blank))
    return protocol.returned(dict(failed={'None':True},type_count=type_count,view=dict(found=True,**e)))


def check(case, output):
    raw=protocol.decode(output);count=raw.get('value',{}).get('type_count')
    require(type(count) is int and 0<=count<=case['max_types'],case['id']+': invalid or excessive type count')
    if 'error' not in case['expected']:
        require(count >= case.get('min_types', 6), case['id'] + ': missing canonical types')
    require(protocol.exact(raw,expected(case,count)),case['id']+': wrong canonical identity, fields or diagnostic')



def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', type_instances_verified=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'type-instances'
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
        payload.write_bytes(case['left'].to_bytes(8,'little')+case['right'].to_bytes(8,'little')+case['source'].encode())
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
    result.update(status='passed', type_instances_verified=True)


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
        ctx.report['type_instances']={}
        accept(ctx.recorder,compiler,ctx.cc,ctx.report['type_instances'])
    report=verify.run_gates(args.output.resolve(),gates=(verify.Gate('type-instances',run,tools=('cc',)),),complete_acceptance=False)
    print('type-instances '+report['status']+' (identities and fields only)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())

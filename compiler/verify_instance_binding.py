"""Observe G5 signatures and body name binding before the storage model."""
import json
import os
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

CELL = 'type Cell<T>={v:T};'
TAG = ('type U=union{a:i32,b:i32};class V{priv t:u8,priv p:U,'
       'invariant((self.t==0 && active(self.p.a)) || (self.t==1 && active(self.p.b)))}')
LIVE = 'linear concept Live{}class H{}'
CASES = [
    CELL + 'fn f()->Cell<i32>{return Cell::<i32>{v:3};}',
    CELL + 'type Alias<T>={v:T};fn f()->Cell<i32>{return Alias::<i32>{v:3};}',
    TAG + CELL + 'type Pair<A,B>={a:A,b:B};fn f()->Pair<Cell<i32>,bool>{'
    'return Pair::<Cell<i32>,bool>{b:true,a:Cell::<i32>{v:7}};}',
    CELL + 'fn wrap<U>(x:U)->Cell<U>{return Cell::<U>{v:x};}',
    'class Mark<T>{v:i32}fn f()->Mark<i32>{return Mark::<bool>{v:1};}',
    'type Choice<T>=union{a:T,b:bool};fn f()->Choice<i32>{return Choice::<i32>{b:true};}',
    LIVE + 'extern fn issue()->H +Live;extern fn release(x:H ~Live);fn main(){release(issue());}',
    CELL + 'fn f()->Cell<i32>{return Cell::<i32>{v:missing};}',
    CELL + 'fn f()->Cell<i32>{return Cell::<i32>{w:1};}',
    CELL + 'fn f()->Cell<i32>{return Cell::<i32,bool>{v:1};}',
    LIVE + 'extern fn invalid()->H ~Live;',
    LIVE + 'extern fn invalid(x:&H ~Live);',
    CELL + 'fn f()->Cell<i32>{return Cell::<i32>{v:true};}',
    CELL + 'fn f(x:Cell<i32>)->Cell<i32>{let y:Cell<i32>=x;return y;}',
]

DRIVER = """import compiler::source as text;
import compiler::resource_bind as b;
import compiler::resource_model as model;
type View = {
    constructors:usize, initializers:usize, bindings:usize, remapped:usize,
    result_matches:usize, declaration:usize, first_rank:usize, first_value:usize,
    parameters_match:bool, consumes:bool, opaque:usize, closed:bool
};
type Output = { error:Option<b::Diagnostic>, view:View };
fn main()->Output{
    let mut o=Output{error:None,view:View{constructors:0,initializers:0,bindings:0,remapped:0,
        result_matches:0,declaration:0,first_rank:0,first_value:0,parameters_match:false,consumes:false,opaque:0,closed:false}};
    let mut raw=vec_new::<u8>(); if io_read_input(&mut raw)!=0{return o;}
    match text::from_bytes(raw){Err(_)=>{return o;},Ok(s)=>{match b::analyze_instances(s){
        Err(e)=>{o.error=Some(e);},
        Ok(p)=>{
            let mut v=o.view;
            v.constructors=b::constructor_count(&p); v.initializers=b::initializer_count(&p);
            v.bindings=b::binding_count(&p);
            let mut result_id=b::instance_count(&p);
            match b::function(&p,0).result_use {Some(u)=>{result_id=b::instance_use(&p,u);},None=>{},};
            if b::parameter_count(&p)!=0{
                let id=b::parameter(&p,0).type_use;
                v.parameters_match=result_id==b::instance_use(&p,id);
                let caps=b::type_use(&p,id).capabilities;
                if caps.count!=0{v.consumes=b::capability(&p,caps.start).consumed;}
            }
            let mut i=0usize;let mut earliest=b::expression_count(&p);
            while i<v.constructors{
                let c=b::constructor(&p,i);
                match b::instance_constructor(&p,i){None=>{return o;},Some(id)=>{
                    let t=b::instance_type(&p,id);
                    if id==result_id{v.result_matches=v.result_matches+1;}
                    if b::expression_source(&p,c.expression)!=c.expression{v.remapped=v.remapped+1;}
                    let mut j=0usize;
                    while j<c.initializers.count{
                        let pos=c.initializers.start+j;let a=b::initializer(&p,pos);
                        let key=b::instance_initializer(&p,pos);
                        let rank=key-t.fields.start;
                        if rank>=t.fields.count || a.field!=b::declaration(&p,c.declaration).fields.start+rank{return o;}
                        if b::instance_type(&p,b::instance_field(&p,key).type_id).kind==1{v.opaque=v.opaque+1;}
                        if a.value<earliest{
                            earliest=a.value;v.first_rank=rank;v.declaration=c.declaration;
                            v.first_value=b::expression_at(&p,a.value).origin.start;
                        }
                        j=j+1;
                    }
                },};
                i=i+1;
            }
            match model::resolve_reference_types(p){
                Err(e)=>{v.closed=e.phase==4 && e.code==10;},Ok(_)=>{},
            };
            o.view=v;
        },
    };},};
    return o;
}"""

# Marker offsets follow the exact UTF-8 inputs. A successful binding still
# stops before checking nominal result types (05) or initializer values (13).
VIEWS = {
    1: dict(first_value='3}'),
    2: dict(first_value='3}', declaration=1),
    3: dict(first_value='true', constructors=2, initializers=3, bindings=1,
            remapped=2, declaration=3, first_rank=1),
    4: dict(first_value='x}', bindings=1, opaque=1),
    5: dict(first_value='1}', result_matches=0),
    6: dict(first_value='true', bindings=1, first_rank=1),
    7: dict(constructors=0, initializers=0, result_matches=0, bindings=2,
            parameters_match=True, consumes=True),
    13: dict(first_value='true', bindings=1),
    14: dict(constructors=0, initializers=0, result_matches=0, bindings=2, parameters_match=True),
}
ERRORS = {
    8: (3, 4, 'missing'), 9: (5, 13, 'w:1'), 10: (2, 12, 'Cell::'),
    11: (5, 6, '~Live'), 12: (5, 6, '~Live'),
}
STAGE0 = {5: 'E2001', 8: 'E1002', 9: 'E2008', 10: 'E2012', 11: 'E2002', 12: 'E2002', 13: 'E2001'}


def expected(index, source):
    from compiler.verify_lexer import position
    view = dict(constructors=0, initializers=0, bindings=0, remapped=0, result_matches=0,
                declaration=0, first_rank=0, first_value=0, parameters_match=False,
                consumes=False, opaque=0, closed=False)
    error = {'None': True}
    if index in ERRORS:
        phase, code, marker = ERRORS[index]
        error = {'Some': dict(phase=phase, code=code, position=position(source, source.index(marker.encode())))}
    else:
        view.update(constructors=1, initializers=1, result_matches=1, closed=True)
        view.update(VIEWS[index])
        if view['first_value']:
            view['first_value'] = source.index(view['first_value'].encode())
    return protocol.returned(dict(error=error, view=view))


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', instance_names_bound=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'instance-binding'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    (root / 'main.cappu').write_text(DRIVER, encoding='utf-8')
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    inputs = []
    for index, case in enumerate(CASES, 1):
        path = root / f'IB-{index:02}.cappu'
        path.write_bytes(case.encode())
        code = STAGE0.get(index)
        output = recorder.run([compiler, 'check', path], expected=int(code is not None))
        if code and f'error[{code}]' not in output:
            raise protocol.ReferenceFailure('instance_binding_mismatch', path.stem + ': Stage 0 diagnostic changed')
        inputs.append(path)
    args = [['--input', path, '--fuel', '50000000'] for path in inputs]
    outputs = vm_queries(recorder, compiler, manifest, standalone, args)
    for index, (path, query, vm) in enumerate(zip(inputs, args, outputs, strict=True), 1):
        native = recorder.run([copied, *query], cwd=standalone, env={**os.environ, 'PATH': ''})
        want = expected(index, path.read_bytes())
        for engine, data in [('vm', vm), ('native', native)]:
            if not protocol.exact(protocol.decode(data), want):
                raise protocol.ReferenceFailure('instance_binding_mismatch', f'{path.stem} {engine}: {data}')
        result['cases'].append(dict(id=path.stem, status='passed', input_sha256=digest(path)))
    result.update(status='passed', instance_names_bound=True)

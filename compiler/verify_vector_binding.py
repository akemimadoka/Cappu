"""Observe G5 builtin Vec call binding before type inference and execution."""
import json
import os
import re
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position
from compiler.verify_query_batch import vm_queries


# Probe one callee per case. The driver also validates all call-to-binding
# links, including nested calls and the owner-local type argument index.
def call(op, arity, *, count=1, kind=0, identity=0, explicit=False, same=False, ordinary=0):
    return dict(calls=count, ordinary=ordinary, operation=op, arity=arity,
                explicit=explicit, kind=kind, identity=identity, same_element=same, consistent=True)


def fail(phase, code):
    return phase, code


# Program, source marker, expected binding or first diagnostic, Stage 0 code.
CASES = [
    ('fn f()->Vec<i32>{return vec_new::<i32>();}', 'vec_new', call(1, 0, explicit=True, identity=1, same=True), None),
    ('fn f()->Vec<i32>{return vec_new();}', 'vec_new', call(1, 0), None),
    ('fn f(){let v:Vec<u8>=vec_new();}', 'vec_new', call(1, 0), None),
    ('fn f(v:&Vec<u8>)->usize{return vec_len(v);}', 'vec_len', call(2, 1), None),
    ('fn f(v:&mut Vec<i32>){let _=vec_try_push(v,3);}', 'vec_try_push', call(3, 2), None),
    ('fn f(v:&mut Vec<i32>){let _=vec_pop(v);}', 'vec_pop', call(4, 1), None),
    ('fn f(v:&Vec<u8>)->u8{return vec_get_copy(v,0);}', 'vec_get_copy', call(5, 2), None),
    ('fn f(v:&mut Vec<i32>){vec_set_copy(v,0,4);}', 'vec_set_copy', call(6, 3), None),
    ('fn f<T:Copy>()->Vec<T>{return vec_new::<T>();}', 'vec_new', call(1, 0, explicit=True, kind=1, same=True), None),
    ('type A={x:u8};type B={x:u8};fn f()->Vec<B>{return vec_new::<A>();}', 'vec_new',
     call(1, 0, explicit=True, kind=3, same=True), None),
    ('class A{x:u8}class B{x:u8}fn f()->Vec<B>{return vec_new::<A>();}', 'vec_new',
     call(1, 0, explicit=True, kind=2), 'E2001'),
    ('fn f()->Vec<Vec<i32>>{return vec_new::<Vec<i32>>();}', 'vec_new',
     call(1, 0, explicit=True, kind=10, same=True), None),
    ('fn f(){let v=vec_new::<usize>();let n=vec_len(&v);}', 'vec_new',
     call(1, 0, count=2, explicit=True, identity=5), None),
    ('fn f(){let v=vec_new::<usize>();let n=vec_len(&v);}', 'vec_len', call(2, 1, count=2), None),
    ('fn f(v:&mut Vec<i32>,w:&Vec<i32>){vec_set_copy(v,0,vec_get_copy(w,0));}', 'vec_get_copy',
     call(5, 2, count=2), None),
    ('fn f(v:&mut Vec<i32>,w:&Vec<i32>){vec_set_copy(v,0,vec_get_copy(w,0));}', 'vec_set_copy',
     call(6, 3, count=2), None),
    ('fn vec_len()->usize{return 7;}fn f()->usize{return vec_len();}', 'vec_len();', call(0, 0, count=0, ordinary=1), None),
    ('fn f()->usize{return vec_new();}fn vec_new()->usize{return 7;}', 'vec_new();', call(0, 0, count=0, ordinary=1), None),
    ('fn vec_len<T:Copy>(x:T)->T{return x;}fn f()->usize{return vec_len::<usize>(7);}', 'vec_len::',
     call(0, 1, count=0, ordinary=1), None),
    ('fn f(){let vec_len:usize=1;vec_len();}', 'vec_len();', fail(3, 5), 'E2001'),
    ('fn f(vec_new:i32){vec_new::<i32>();}', 'vec_new::', fail(3, 5), 'E2001'),
    ('fn f(){let v=vec_new::<u8,u32>();}', 'vec_new', fail(3, 15), 'E2012'),
    ('fn f(){let v=vec_new::<i32>(0);}', 'vec_new', fail(3, 15), 'E2012'),
    ('fn f(v:&Vec<u8>){let n=vec_len::<u8>(v);}', 'vec_len', fail(3, 15), 'E2012'),
    ('fn f(v:&Vec<u8>){let n=vec_len(v,0);}', 'vec_len', fail(3, 15), 'E2012'),
    ('fn f(v:&mut Vec<u8>){let _=vec_try_push(v);}', 'vec_try_push', fail(3, 15), 'E2012'),
    ('fn f(){let _=vec_pop();}', 'vec_pop', fail(3, 15), 'E2012'),
    ('fn f(v:&Vec<u8>){let _=vec_get_copy(v);}', 'vec_get_copy', fail(3, 15), 'E2012'),
    ('fn f(v:&mut Vec<u8>){vec_set_copy(v,0);}', 'vec_set_copy', fail(3, 15), 'E2012'),
    ('fn f(v:&Vec<u8>){let _=vec_length(v);}', 'vec_length', fail(3, 4), 'E1002'),
    ('fn f(){let x=vec_len;}', 'vec_len', fail(3, 4), 'E1002'),
    ('fn f(v:&mut Vec<u8>){vec_set_copy(v,0,missing);}', 'missing', fail(3, 4), 'E1002'),
    ('fn f(){let v=vec_new();}', 'vec_new', call(1, 0), 'E2012'),
    ('fn f(v:&Vec<i32>){let _=vec_try_push(v,1);}', 'vec_try_push', call(3, 2), 'E2007'),
    ('fn f(v:Vec<u8>){let n=vec_len(v);}', 'vec_len', call(2, 1), 'E2001'),
    ('fn f(){let v=vec_new::<&u8>();}', '&u8', fail(2, 10), 'E0002'),
    ('fn f(v:Vec<&i32>){}', 'Vec', fail(4, 10), 'E0002'),
    ('fn f(v:&Vec<i32>)->usize{return add(vec_len(v));}fn add(n:usize)->usize{return n;}',
     'vec_len', call(2, 1, ordinary=1), None),
    ('fn f(){let a=vec_new::<usize>();let b=vec_new::<u8>();let c=vec_new::<i32>();}', 'vec_new::<u8>',
     call(1, 0, count=3, explicit=True, identity=3), None),
    ('fn f(){let a=vec_new::<usize>();let b=vec_new::<u8>();let c=vec_new::<i32>();}', 'vec_new::<i32>',
     call(1, 0, count=3, explicit=True, identity=1), None),
    ('fn f()->usize{let a=vec_new::<i32>();let b:Vec<u8>=vec_new();return vec_len(&b);}', 'vec_new()',
     call(1, 0, count=3), None),
    ('class Vec<T>{x:T}fn f(v:Vec<i32>)->usize{return vec_len(v);}', 'vec_len', call(2, 1), 'E2001'),
    ('type U=union{a:Vec<u8>,b:u8};fn f(u:U,v:&Vec<u8>)->usize{return vec_len(v);}', 'vec_len', call(2, 1), 'E0002'),
    ('fn f()->Vec<u8>{let a=vec_new::<usize>();return vec_new::<u8>();}', 'vec_new::<u8>',
     call(1, 0, count=2, explicit=True, identity=3, same=True), None),
    ('fn f(v:&mut Vec<Vec<u8>>){let _=vec_try_push(v,vec_new::<u8>());}', 'vec_new',
     call(1, 0, count=2, explicit=True, identity=3), None),
]


DRIVER = """import compiler::resource_bind as b;
import compiler::source as text;
type View = {
    calls:usize, ordinary:usize, operation:u8, arity:usize, explicit:bool,
    kind:u8, identity:usize, same_element:bool, consistent:bool
};
type Output = { error:Option<b::Diagnostic>, view:Option<View> };
fn inspect(owner:&b::VectorBindings, at:usize)->View {
    let p=b::vector_view(owner);
    let mut v=View{calls:b::vector_call_count(owner),ordinary:0,operation:0,arity:0,
        explicit:false,kind:0,identity:0,same_element:false,consistent:false};
    let mut i=0usize;let mut found=0usize;let mut calls=0usize;
    while i<b::binding_count(p){
        let x=b::binding(p,i);
        if x.kind==2{
            v.ordinary=v.ordinary+1;
            if x.token.start==at{
                found=found+1;
                v.arity=b::function(p,x.index).parameters.count;
            }
        }
        if x.kind==6{
            if x.index!=calls || x.index>=v.calls{return v;}
            calls=calls+1;
            let op=b::vector_call(owner,x.index);
            let e=b::expression_at(p,op.expression);
            if e.kind!=4 || e.left!=x.expression{return v;}
            match b::expression_at(p,e.left).token{
                None=>{return v;},Some(t)=>{if t.start!=x.token.start{return v;}},
            };
            if x.token.start==at{
                found=found+1;
                v.operation=op.operation;v.arity=e.arguments.count;
                match op.element_use{
                    Some(u)=>{
                        v.explicit=true;
                        let id=b::instance_use(p,u);
                        let t=b::instance_type(p,id);v.kind=t.kind;v.identity=t.identity;
                        match b::function(p,x.function).result_use{
                            Some(r)=>{
                                let result=b::instance_type(p,b::instance_use(p,r));
                                if result.kind==10{v.same_element=b::instance_argument(p,result.arguments.start)==id;}
                            },None=>{},
                        };
                    },None=>{},
                };
            }
        }
        i=i+1;
    }
    i=0;
    while i<b::type_use_count(p){
        let u=b::type_use(p,i);
        let mut id=b::instance_use(p,i);
        let t=b::instance_type(p,id);
        if t.kind>=5 && t.kind<=8{id=b::instance_argument(p,t.arguments.start);}
        let base=b::instance_type(p,id);
        if (base.kind==10)!=(u.kind==5) || (u.kind==5 && id!=u.index){return v;}
        i=i+1;
    }
    v.consistent=found==1 && calls==v.calls;
    return v;
}
fn main()->Output{
    let mut o=Output{error:None,view:None};
    let mut raw=vec_new::<u8>();if io_read_input(&mut raw)!=0 || vec_len(&raw)<2{return o;}
    let at=(vec_get_copy(&raw,0) as usize)+(vec_get_copy(&raw,1) as usize)*256;
    let mut src=vec_new::<u8>();let mut i=2usize;
    while i<vec_len(&raw){
        match vec_try_push(&mut src,vec_get_copy(&raw,i)){Some(_)=>{return o;},None=>{},};
        i=i+1;
    }
    match text::from_bytes(src){
        Err(_)=>{},Ok(s)=>{match b::analyze_vectors(s){
            Err(e)=>{o.error=Some(e);},Ok(owner)=>{o.view=Some(inspect(&owner,at));},
        };},
    };
    return o;
}
"""


def expected(case):
    src, marker, want, _ = case
    if isinstance(want, tuple):
        e = dict(phase=want[0], code=want[1], position=position(src.encode(), src.encode().index(marker.encode())))
        return protocol.returned(dict(error={'Some': e}, view={'None': True}))
    return protocol.returned(dict(error={'None': True}, view={'Some': want}))


def payload(case):
    src, marker, _, _ = case
    raw = src.encode()
    return raw.index(marker.encode()).to_bytes(2, 'little') + raw


def check(name, case, data):
    if not protocol.exact(protocol.decode(data), expected(case)):
        raise protocol.ReferenceFailure('vector_binding_mismatch', name + ': ' + data)


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', vector_calls_bound=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'vector-binding'
    standalone = root / 'standalone'
    standalone.mkdir(parents=True)
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    (root / 'main.cappu').write_text(DRIVER, encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    queries = []
    for i, case in enumerate(CASES, 1):
        path = root / f'VB-{i:02}.cappu'
        src, _, _, code = case
        path.write_bytes(src.encode())
        out = recorder.run([compiler, 'check', path], expected=2 if code == 'E0002' else int(code is not None))
        if re.findall(r'error\[(E[0-9]+)\]', out) != ([code] if code else []):
            raise protocol.ReferenceFailure('vector_binding_mismatch', path.stem + ': Stage 0 diagnostic changed')
        query = path.with_suffix('.bin')
        query.write_bytes(payload(case))
        queries.append(['--input', query, '--fuel', '50000000'])
    outputs = vm_queries(recorder, compiler, manifest, standalone, queries)
    for case, args, vm in zip(CASES, queries, outputs, strict=True):
        name = args[1].stem
        check(name + ' VM', case, vm)
        native = recorder.run([copied, *args], cwd=standalone, env={**os.environ, 'PATH': ''})
        check(name + ' native', case, native)
        result['cases'].append(dict(id=name, status='passed', input_sha256=digest(args[1])))
    bad = root / 'not-ordinary'
    bad.mkdir()
    (bad / 'main.cappu').write_text('import compiler::resource_bind as b;'
                                    'fn leak(v:b::VectorBindings)->b::Bound{return v;}fn main(){}', encoding='utf-8')
    shutil.copy2(manifest, bad / manifest.name)
    if 'error[E2001]' not in recorder.run([compiler, 'check', bad / manifest.name], expected=1):
        raise protocol.ReferenceFailure('vector_binding_mismatch', 'vector result escaped as ordinary Bound')
    result.update(status='passed', vector_calls_bound=True)

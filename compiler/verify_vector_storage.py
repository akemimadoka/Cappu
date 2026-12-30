"""G5 vector descriptors, element identities and owner boundaries."""
import json
import os
import re
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position
from compiler.verify_query_batch import vm_queries

CASES = [
    'fn f(x:Vec<u8>)->Vec<u8>{return x;}',
    'fn f(x:&Vec<u8>,y:&mut Vec<u8>)->usize{return vec_len(x);}',
    'fn f(x:Vec<i32>,y:Vec<u8>){}',
    'type A={x:i32};type B={x:i32};fn f(x:Vec<A>,y:Vec<B>){}',
    'class A{x:i32}class B{x:i32}fn f(x:Vec<A>,y:Vec<B>){}',
    'class Mark<T>{x:i32}fn f(x:Vec<Mark<i32>>,y:Vec<Mark<bool>>){}',
    'type Cell<T>={v:Vec<T>};fn f(x:Cell<u8>,y:Vec<u8>){}',
    'class Cell<T>{v:Vec<T>}fn f(x:Cell<i32>,y:Vec<i32>){}',
    'class Vec<T>{x:T}fn f(x:Vec<i32>){}',
    'fn f(){let a=vec_new::<i32>();let b=vec_new::<i32>();let c=vec_new::<u8>();}',
    'fn f()->Vec<usize>{return vec_new::<usize>();}',
    'fn f()->Vec<usize>{return vec_new();}',
    'fn f(){let a=vec_new();}',
    'fn f(){let a=vec_new::<Vec<i32>>();}',
    'fn vec_new<T:Copy>(x:T)->T{return x;}fn f()->i32{return vec_new::<i32>(4);}',
    'fn f<T:Copy>(x:Vec<T>)->Vec<T>{return x;}',
    'fn f<T:allow drop>(x:Vec<T>)->Vec<T>{return x;}',
    'fn f<T>(x:Vec<T>)->Vec<T>{return x;}',
    'fn f<T>(x:&Vec<T>,y:&mut Vec<T>)->usize{return vec_len(x);}',
    'fn f<T>(x:Vec<Vec<T>>)->Vec<Vec<T>>{return x;}',
    'type W<T>={v:Vec<T>};fn f<T>(x:W<T>)->W<T>{return x;}',
    'class Node{kids:Vec<Node>}fn f(x:Node)->Node{return x;}',
    'class A{bs:Vec<B>}class B{xs:Vec<A>}fn f(x:A)->A{return x;}',
    'linear concept Live{}class H{}fn f(x:Vec<H +Live>)->Vec<H +Live>{return x;}',
    'linear concept Live{}class H{}class Node{kids:Vec<Node>,h:H +Live}fn f(x:Node)->Node{return x;}',
    'linear concept Live{}class H{}type W={v:Vec<H +Live>};fn f(x:Vec<W>)->Vec<W>{return x;}',
    'linear concept Live{}class H{}class M<T>{x:u8}fn f(x:Vec<M<H +Live>>,y:Vec<M<H>>){}',
    'type U=union{v:Vec<u8>,n:u8};fn f(x:U){}',
    'type Cell<T>={x:T};type U<T>=union{v:Cell<T>,n:u8};fn f(x:U<Vec<u8>>){}',
    'type Has={r:&i32};fn f(x:Vec<Has>){}',
    'type Has={r:&i32};fn f(){let v=vec_new::<Has>();}',
    'fn f(x:Vec<&u8>){}',
    'fn f(x:&[u8]){}',
    'extern fn f(x:&Vec<i32>);',
    'fn f(v:&Vec<i32>){let n=vec_len(v,0);}',
    'fn f(x:Vec<u8>)->Vec<i32>{return x;}',
    'fn f<T>(x:Vec<T>)->Vec<T>{let v=vec_new::<T>();return x;}',
    'fn f(x:&mut Vec<i32>,y:&Vec<i32>){vec_set_copy(x,0,vec_get_copy(y,0));}',
    'fn f(x:Vec<i32>)->Vec<i32>{let mut v=x;let _=vec_try_push(&mut v,1);let _=vec_pop(&mut v);return v;}',
    'linear concept Live{}class H{}fn f(){let v=vec_new::<H +Live>();}',
    'class A{pub copy,x:i32}fn f(x:Vec<A>){}',
    'fn f<T>(x:T){let v=vec_new::<T>();}',
    'fn f(x:&Vec<i32>)->&Vec<i32> ensures borrows{return <- x;}{return x;}',
    'type U=union{x:i32,y:u8};fn f(x:Vec<U>){}',
    'fn f(x:Vec<Vec<i32>>)->Vec<Vec<i32>>{return x;}',
    'linear concept P{}linear concept Q{}class H{}fn f(x:&Vec<H +P>,y:&Vec<H +Q>){}',
    'linear concept P{}linear concept Q{}class H{}fn f(x:&Vec<H +Q +P>,y:&Vec<H +P +Q>){}',
    'linear concept P{}class H{}fn f(x:&Vec<H>,y:&Vec<H +P>){}',
    'fn f(){let a=vec_new::<Vec<u8>>();let b=vec_new::<u8>();}',
    'type R={x:i32};type S={x:i32};fn f(){let a=vec_new::<R>();let b=vec_new::<S>();}',
    'fn f(x:Vec<void>)->Vec<void>{return x;}',
    'class Vec<T>{x:T}fn f(){let a=vec_new::<i32>();let b=vec_len(&a);}',
    'type R={x:Vec<u8>};type U=union{a:R,b:u8};fn f(x:U){}',
    'class Mark<T>{x:u8}type U=union{v:Mark<Vec<u8>>,x:u8};fn f(x:U){}',
    'type Holder<T>={v:T};fn f(v:&mut Vec<Holder<usize>>){let x=vec_pop(v);}',
    'fn f<T:allow drop>(x:&Vec<T>)->usize{return vec_len(x);}',
]

STAGE = {
    13:'E2012', 22:'E1004', 23:'E1004', 25:'E1004', 28:'E0002', 29:'E0002',
    30:'E0002', 31:'E0002', 32:'E0002', 34:'E0002', 35:'E2012', 36:'E2001',
    37:'E3002', 40:'E3002', 42:'E2009', 53:'E0002',
}
# Each marker identifies the failing token in its original source.
ERRORS = {
    22:(4,10,'Node{'), 23:(4,10,'A{bs:'), 25:(4,10,'Node{'),
    28:(4,10,'U=union'), 29:(4,10,'U<T>='), 30:(5,10,'Vec<Has>'),
    31:(4,10,'&i32'), 32:(4,10,'Vec<&u8>'), 33:(2,10,'&[u8]'),
    34:(4,10,'x:&Vec'), 35:(3,15,'vec_len'), 43:(4,10,'&Vec<i32> ensures'),
    53:(4,10,'U=union'),
}


def view(vectors=1, first=7, *, drops=True, copies=False, same=False, field=False,
         element=0, scalar=0, nested=0, obligations=0, copy_elements=0, explicit=0, omitted=0):
    return dict(vectors=vectors, nested=nested, obligated=obligations, copy_elements=copy_elements,
                explicit=explicit, omitted=omitted, first=first, copies=copies, drops=drops,
                element=element, scalar=scalar, same=same, field_matches=field, consistent=True)


VIEWS = {
    1:view(scalar=3, copy_elements=1),
    2:view(first=4, copies=True, same=True, scalar=3, copy_elements=1),
    3:view(2, scalar=1, copy_elements=2),
    4:view(element=1, same=True, copy_elements=1),
    5:view(2, element=2),
    6:view(2, element=2),
    7:view(2, 1, field=True, obligations=1, copy_elements=1),
    8:view(2, 2, field=True, obligations=1, copy_elements=1),
    9:view(0, 2),
    10:view(2, 0, drops=False, copy_elements=2, explicit=3, scalar=1),
    11:view(1, 0, drops=False, explicit=1, copy_elements=1, scalar=5),
    12:view(1, 0, drops=False, omitted=1, copy_elements=1, scalar=5),
    13:view(0, 0, drops=False, omitted=1),
    14:view(2, 0, drops=False, nested=1, copy_elements=1, explicit=1, scalar=1),
    15:view(0, 6, copies=True),
    16:view(element=6, copy_elements=1),
    17:view(element=6),
    18:view(element=6, drops=False, obligations=1),
    19:view(first=4, copies=True, same=True, element=6, obligations=1),
    20:view(2, element=7, nested=1, drops=False, obligations=2),
    21:view(2, 1, drops=False, obligations=2),
    24:view(element=2, drops=False, obligations=1),
    26:view(2, element=1, drops=False, obligations=2),
    27:view(2, element=2),
    36:view(2, scalar=3, copy_elements=2),
    37:view(element=6, drops=False, obligations=1, explicit=1),
    38:view(first=5, same=True, scalar=1, copy_elements=1),
    39:view(scalar=1, copy_elements=1),
    40:view(1, 0, drops=False, explicit=1, element=2, obligations=1),
    41:view(element=2, copy_elements=1),
    42:view(1, 6, drops=False, obligations=1, explicit=1),
    44:view(element=3, copy_elements=1),
    45:view(2, element=7, nested=1, copy_elements=1),
    46:view(2, 4, copies=True, element=2, obligations=2),
    47:view(1, 4, copies=True, same=True, element=2, obligations=1),
    48:view(2, 4, copies=True, element=2, obligations=1),
    49:view(2, 0, drops=False, nested=1, copy_elements=1, explicit=2, scalar=3),
    50:view(1, 0, drops=False, explicit=2, copy_elements=1, element=1),
    51:view(copy_elements=1),
    52:view(1, 0, drops=False, explicit=1, copy_elements=1, scalar=1),
    54:view(1, 3, copy_elements=1),
    55:view(first=5, copy_elements=1, element=1),
    56:view(first=4, copies=True, element=6),
}


DRIVER = """import compiler::resource_model as m;
import compiler::resource_bind as b;
import compiler::source as text;

type View = {
    vectors:usize, nested:usize, obligated:usize, copy_elements:usize, explicit:usize, omitted:usize,
    first:u8, copies:bool, drops:bool, element:u8, scalar:usize,
    same:bool, field_matches:bool, consistent:bool
};
type Output = {error:Option<m::Diagnostic>,view:Option<View>, closed:bool};

fn base(p:&m::Types,id:usize)->usize{
    let t=m::type_info(p,id);
    if t.kind==4 || t.kind==5{return t.base;}
    return id;
}
fn inspect(o:&m::VectorTypes)->View{
    let p=m::vector_view(o);
    let mut v=View{vectors:m::vector_count(o),nested:0,obligated:0,copy_elements:0,explicit:0,omitted:0,
        first:0,copies:false,drops:false,element:0,scalar:0,same:false,field_matches:false,consistent:false};
    let mut focus=6usize;
    if m::parameter_count(p)>0{
        let id=m::parameter(p,0).type_id;
        let first=m::type_info(p,id);
        v.first=first.kind;v.copies=first.copyable;v.drops=first.discardable;
        focus=base(p,id);
        if m::parameter_count(p)>1{
            let next=base(p,m::parameter(p,1).type_id);
            v.same=focus==next;
            if first.fields.count!=0{v.field_matches=m::field(p,first.fields.start).type_id==next;}
        }
    }
    let mut i=0usize;
    let mut all=0usize;
    while i<m::type_count(p){
        if m::type_info(p,i).kind==7{all=all+1;}
        i=i+1;
    }
    if all!=v.vectors{return v;}
    i=0;
    while i<v.vectors{
        let entry=m::vector(o,i);
        let t=m::type_info(p,entry.storage);
        let e=m::type_info(p,entry.element);
        if t.kind!=7 || t.copyable || t.discardable!=e.discardable || t.opaque || t.base!=entry.storage
            || t.fields.count!=0 || t.projections.count!=0 || t.capabilities.count!=0
            || t.declaration!=m::declaration_count(p){return v;}
        match m::vector_of(o,entry.element){
            None=>{return v;},Some(id)=>{if id!=entry.storage{return v;}},
        };
        let mut j=0usize;
        let mut shared=0usize;let mut exclusive=0usize;
        while j<m::type_count(p){
            let r=m::type_info(p,j);
            if r.base==entry.storage && (r.kind==4 || r.kind==5){
                if r.fields.count!=0 || r.projections.count!=0 || r.capabilities.count!=0
                    || r.copyable!=(r.kind==4) || !r.discardable{return v;}
                if r.kind==4{shared=shared+1;}else{exclusive=exclusive+1;}
            }
            j=j+1;
        }
        if shared!=1 || exclusive!=1{return v;}
        if e.kind==7{v.nested=v.nested+1;}
        if !t.discardable{v.obligated=v.obligated+1;}
        if e.copyable{v.copy_elements=v.copy_elements+1;}
        if entry.storage==focus || (focus==6 && i==0){
            v.element=e.kind;if e.kind==0{v.scalar=entry.element;}
        }
        i=i+1;
    }
    i=0;
    while i<m::vector_call_count(o){
        let call=m::vector_call(o,i);
        if call.operation==1{
            match call.element_use{
                None=>{v.omitted=v.omitted+1;},
                Some(u)=>{
                    v.explicit=v.explicit+1;
                    match m::vector_of(o,m::use_type(p,u)){
                        None=>{return v;},Some(_)=>{},
                    };
                },
            };
        }
        i=i+1;
    }
    v.consistent=true;
    return v;
}
fn closed(src:text::Source, references:bool)->bool{
    match b::analyze_vectors(src){
        Err(_)=>{return false;},
        Ok(owner)=>{
            let raw=b::into_vector_program(owner);
            if references{
                match m::resolve_reference_types(raw){
                    Err(e)=>{return e.phase==4 && e.code==10;},Ok(_)=>{return false;},
                };
            }
            match m::resolve(raw){
                Err(e)=>{return e.phase==4 && e.code==10;},Ok(_)=>{return false;},
            };
        },
    };
}
fn main()->Output{
    let mut out=Output{error:None,view:None,closed:false};
    let mut raw=vec_new::<u8>();if io_read_input(&mut raw)!=0{return out;}
    let mut a=vec_new::<u8>();let mut b0=vec_new::<u8>();let mut at=0usize;
    while at<vec_len(&raw){
        let x=vec_get_copy(&raw,at);
        match vec_try_push(&mut a,x){None=>{},Some(_)=>{return out;},};
        match vec_try_push(&mut b0,x){None=>{},Some(_)=>{return out;},};
        at=at+1;
    }
    match text::from_bytes(raw){
        Err(_)=>{},Ok(s)=>{match m::analyze_vectors(s){
            Err(e)=>{out.error=Some(e);},
            Ok(o)=>{out.view=Some(inspect(&o));},
        };},
    };
    match out.error{Some(_)=>{return out;},None=>{},};
    match text::from_bytes(a){Err(_)=>{return out;},Ok(s)=>{if !closed(s,false){return out;}},};
    match text::from_bytes(b0){Err(_)=>{return out;},Ok(s)=>{out.closed=closed(s,true);},};
    return out;
}
"""


def expected(i, source):
    if i in ERRORS:
        phase, code, token = ERRORS[i]
        err = dict(phase=phase, code=code, position=position(source, source.index(token.encode())))
        return protocol.returned(dict(error={'Some': err}, view={'None': True}, closed=False))
    return protocol.returned(dict(error={'None': True}, view={'Some': VIEWS[i]}, closed=True))


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', vector_storage_verified=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'vector-storage'
    isolated = root / 'standalone'
    isolated.mkdir(parents=True)
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    (root / 'main.cappu').write_text(DRIVER, encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = isolated / binary.name
    shutil.copy2(binary, copied)
    queries = []
    for i, src in enumerate(CASES, 1):
        path = root / f'VS-{i:02}.cappu'
        path.write_bytes(src.encode())
        code = STAGE.get(i)
        out = recorder.run([compiler, 'check', path], expected=2 if code == 'E0002' else int(code is not None))
        if re.findall(r'error\[(E[0-9]+)\]', out) != ([code] if code else []):
            raise protocol.ReferenceFailure('vector_storage_mismatch', path.stem + ': Stage 0 diagnostic changed')
        queries.append(['--input', path, '--fuel', '50000000'])
    outputs = vm_queries(recorder, compiler, manifest, isolated, queries)
    for i, (args, vm) in enumerate(zip(queries, outputs, strict=True), 1):
        path = args[1]
        native = recorder.run([copied, *args], cwd=isolated, env={**os.environ, 'PATH': ''})
        want = expected(i, path.read_bytes())
        for mode, data in [('VM', vm), ('native', native)]:
            if not protocol.exact(protocol.decode(data), want):
                raise protocol.ReferenceFailure('vector_storage_mismatch', f'{path.stem} {mode}: {data}')
        result['cases'].append(dict(id=path.stem, status='passed', input_sha256=digest(path)))
    # A borrowed view cannot be handed off to an ordinary body checker.
    bad = root / 'unseal'
    bad.mkdir()
    (bad / 'main.cappu').write_text('import compiler::resource_model as m;'
                                   'fn leak(v:m::VectorTypes)->m::Types{return v.model;}fn main(){}', encoding='utf-8')
    shutil.copy2(manifest, bad / manifest.name)
    if 'error[E1012]' not in recorder.run([compiler, 'check', bad / manifest.name], expected=1):
        raise protocol.ReferenceFailure('vector_storage_mismatch', 'private model exposed')
    result.update(status='passed', vector_storage_verified=True)

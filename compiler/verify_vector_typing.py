"""G5 vector call typing, independently of moves and borrowing."""
import json
import os
import re
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position
from compiler.verify_query_batch import vm_queries

TAG = ('type U=union{a:u8,b:u8};class O{priv t:u8,priv p:U,'
       'invariant((self.t==0 && active(self.p.a)) || (self.t==1 && active(self.p.b))) pub match{A:a,B:b}}')

CASES = [
    'fn f()->Vec<u8>{return vec_new::<u8>();}',
    'fn f()->Vec<i32>{return vec_new();}',
    'fn f(){let a:Vec<bool>=vec_new();}',
    'fn f()->usize{let a=vec_new::<u8>();return vec_len(&a);}',
    'fn f(a:&Vec<u8>)->usize{return vec_len(a);}',
    'fn f(a:&mut Vec<u8>)->usize{return vec_len(a);}',
    'fn f(a:&Vec<bool>)->bool{return vec_get_copy(a,0);}',
    'fn f(a:&mut Vec<i32>)->i32{return vec_get_copy(a,1);}',
    'fn f(a:&mut Vec<u8>){vec_set_copy(a,1,255);}',
    'fn f(a:&mut Vec<i32>,b:&Vec<i32>){vec_set_copy(a,0,vec_get_copy(b,0));}',
    'fn f(a:Vec<u8>)->usize{let v=&a;let n=vec_len(v);return n;}',
    'fn f(a:Vec<u8>)->Vec<u8>{let mut v=a;vec_set_copy(&mut v,0,3);return v;}',
    'fn f(a:&mut Vec<u8>){vec_set_copy(&mut *a,0,1);}',
    'fn f(a:&mut Vec<i32>)->usize{return vec_len(&*a);}',
    'fn f(a:&Vec<Vec<i32>>)->usize{return vec_len(a);}',
    'fn f<T:Copy>(a:&Vec<T>)->T{return vec_get_copy(a,0);}',
    'fn f<T:Copy>(a:&mut Vec<T>,x:T){vec_set_copy(a,0,x);}',
    'fn f<T>(a:&Vec<T>)->usize{return vec_len(a);}',
    'fn f<T:allow drop>()->Vec<T>{return vec_new::<T>();}',
    'fn f(a:&mut Vec<void>){vec_set_copy(a,0,());}',
    'fn f(a:&Vec<void>){vec_get_copy(a,0);}',
    'type S={x:u8};type R={x:u8};fn f(a:&mut Vec<R>){vec_set_copy(a,1,S{x:3});}',
    'type P<T>={x:T};fn f(a:&Vec<P<i32>>)->i32{return vec_get_copy(a,0).x;}',
    'class C{pub copy,x:i32}fn f(a:&Vec<C>)->C{return vec_get_copy(a,1);}',
    'class C{x:i32}fn f(a:&Vec<C>)->usize{return vec_len(a);}',
    'type Box<T>={v:Vec<T>};fn f(b:&Box<i32>)->i32{return vec_get_copy(&b.v,1);}',
    'type Box<T>={v:Vec<T>};fn f(b:&mut Box<i32>){vec_set_copy(&mut b.v,0,7);}',
    'type Box<T>={v:Vec<T>};fn f()->Box<i32>{return Box::<i32>{v:vec_new()};}',
    'fn g(v:Vec<u8>)->usize{return vec_len(&v);}fn f()->usize{return g(vec_new());}',
    'fn f(a:&mut Vec<u8>){let v=vec_get_copy(a,0);vec_set_copy(a,0,v);}',
    'fn f(a:&Vec<usize>,b:&Vec<u8>)->u8{return vec_get_copy(b,vec_get_copy(a,0));}',
    'fn f(a:&Vec<u8>)->u8{return 2+vec_get_copy(a,0);}',
    'fn f(a:&Vec<bool>)->bool{return !vec_get_copy(a,0);}',
    'fn vec_len(v:i32)->i32{return v;}fn f()->i32{return vec_len(1);}',
    'class Vec<T>{v:T}fn f()->usize{let x=vec_new::<u8>();return vec_len(&x);}',
    'fn f(a:&Vec<u8>)->usize{let r=&*a;return vec_len(r);}',
    'fn f(a:&mut Vec<u8>){let v=&mut *a;vec_set_copy(v,0,1);}',
    'fn f()->Vec<Vec<u8>>{return vec_new::<Vec<u8>>();}',
    'fn f()->usize{let v:Vec<u8>=vec_new();let n=vec_len(&v);return n;}',
    'fn f(a:&mut Vec<bool>){vec_set_copy(a,0,false);}',
    'fn f(){let v=vec_new();}',
    'fn f()->i32{return vec_new();}',
    'fn f()->Vec<i32>{return vec_new::<u8>();}',
    'fn f(a:Vec<i32>)->usize{return vec_len(a);}',
    'fn f(a:&i32)->usize{return vec_len(a);}',
    'fn f(a:&Vec<i32>){vec_set_copy(a,0,1);}',
    'fn f(a:&mut Vec<u8>){vec_set_copy(a,0,true);}',
    'fn f(a:&Vec<u8>)->bool{return vec_get_copy(a,0);}',
    'fn f(a:&Vec<u8>)->u8{return vec_get_copy(a,true);}',
    'fn f(a:&Vec<u8>,i:i32)->u8{return vec_get_copy(a,i);}',
    'fn f(a:&mut Vec<u8>){vec_set_copy(a,0,256);}',
    'class N{x:i32}fn f(a:&Vec<N>)->N{return vec_get_copy(a,0);}',
    'fn f<T>(a:&Vec<T>)->T{return vec_get_copy(a,0);}',
    'fn f<T:allow drop>(a:&mut Vec<T>,x:T){vec_set_copy(a,0,x);}',
    'fn f(a:&Vec<Vec<u8>>)->Vec<u8>{return vec_get_copy(a,1);}',
    'class A{pub copy,v:i32}class B{pub copy,v:i32}fn f(a:&mut Vec<A>,b:B){vec_set_copy(a,1,b);}',
    'fn f(a:&mut Vec<i32>){let x=vec_try_push(a,1);}',
    'fn f(a:&mut Vec<i32>){let x=vec_pop(a);}',
    'fn f(a:&Vec<i32>)->usize{return vec_len(a,1);}',
    'fn f(a:&Vec<i32>)->i32{return vec_get_copy::<i32>(a,0);}',
    'fn f(a:Vec<i32>){vec_set_copy(&mut a,0,1);}',
    'fn f(a:Vec<i32>){let mut v=a;vec_set_copy(&mut v,0,vec_get_copy(&v,1));}',
    'fn f(a:Vec<i32>)->usize{let b=a;return vec_len(&a);}',
    'fn f(a:&Vec<i32>)->i32{return vec_get_copy(a,18446744073709551616);}',
    'fn f(a:&Vec<i32>)->i32{return vec_get_copy(a,0,0);}',
    'fn f(a:&mut Vec<u8>)->i32{return vec_set_copy(a,0,1);}',
    'fn f(a:&mut Vec<usize>){vec_set_copy(a,0,vec_len(a));}',
    'fn f(x:i32)->usize{return vec_len(&x);}',
    'class Vec<T>{v:T}fn f(a:&Vec<i32>)->usize{return vec_len(a);}',
    'fn f(a:&Vec<i32>)->i32{let i=0;return vec_get_copy(a,i);}',
    'fn f()->Vec<i32>{let mut x=vec_new::<i32>();x=vec_new();return x;}',
    'fn f(a:&mut Vec<u8>){vec_set_copy(a,vec_len(a),1);}',
    'fn f(a:&Vec<u8>)->i32{return vec_get_copy(a,0).x;}',
    'fn f(a:&Vec<i32>)->usize{let x=vec_len(a);return x;}',
    'fn f(a:&Vec<i32>)->i32{return vec_get_copy(a,-1);}',
    'fn f()->Vec<u8>{let x=vec_new();return x;}',
    'fn f(a:&Vec<i32>)->usize{let n=vec_len(&a);return n;}',
    'fn f(a:&Vec<i32>)->i32{return vec_get_copy(a,vec_len(a)-1);}',
    'fn f(a:&Vec<i32>)->i32{let x=vec_get_copy(a,0);return x;}',
    'fn f(a:&Vec<i32>)->bool{return vec_len(a)==0;}',
    TAG + 'fn f(o:O)->Vec<u8>{return match o{A(_)=>vec_new(),B(_)=>vec_new::<u8>()};}',
    TAG + 'fn f(a:&Vec<u8>,o:O)->u8{return match o{A(_)=>vec_get_copy(a,0),B(n)=>n};}',
    TAG + 'fn f(a:&mut Vec<u8>,o:O){vec_set_copy(a,0,match o{A(n)=>n,B(_)=>7});}',
    TAG + 'fn f(a:&Vec<u8>,o:O)->u8{return vec_get_copy(a,match o{A(_)=>0,B(_)=>1});}',
    TAG + 'fn f(o:O)->usize{let x=match o{A(_)=>vec_new::<u8>(),B(_)=>vec_new()};return vec_len(&x);}',
    TAG + 'fn f(a:&Vec<u8>,o:O)->u8{return vec_get_copy(a,match o{A(_)=>{return 1;},B(_)=>1});}',
    TAG + 'fn f(a:&mut Vec<u8>,o:O){vec_set_copy(a,1,match o{A(_)=>true,B(_)=>false});}',
    TAG + 'fn f(a:&Vec<u8>,o:O)->u8{return vec_get_copy(a,match o{A(n)=>n,B(n)=>n});}',
    TAG + 'fn f(o:O)->Vec<u8>{return match o{A(_)=>vec_new::<i32>(),B(_)=>vec_new::<u8>()};}',
    TAG + 'fn f(a:&mut Vec<u8>,o:O){let v=&mut *a;vec_set_copy(v,0,match o{A(_)=>0,B(_)=>1});}',
    'fn f(x:Vec<u8>,y:Vec<u8>){let mut a=x;let b=y;vec_set_copy(&mut a,vec_len(&b),vec_get_copy(&b,0));}',
    'type R<T>={field:Vec<T>};fn f<T:Copy>(r:&R<T>)->T{return vec_get_copy(&r.field,1);}',
    'fn f<T:Copy>(a:&Vec<T>)->Vec<T>{return vec_new();}',
    'class R{pub copy,x:u8}fn f(a:&Vec<R>)->u8{return vec_get_copy(a,1).x;}',
    'fn f(a:&mut Vec<bool>){vec_set_copy(a,1,vec_new());}',
    'fn f(a:&mut Vec<u8>,b:&Vec<i32>){vec_set_copy(a,0,vec_get_copy(b,0));}',
    'fn f(a:&mut Vec<u8>){vec_set_copy(&*a,0,1);}',
    'fn f(a:&mut Vec<u8>)->usize{return vec_len(&mut *a);}',
    'fn f(a:&Vec<u8>)->usize{let x=vec_new();return vec_len(&x);}',
    'fn f()->Vec<u8>{return vec_new::<bool>();}',
]

# Stage 0 includes ownership and borrow checks. VT-57/58 need Option<T>.
STAGE = {
    41:'E2012', 42:'E2001', 43:'E2001', 44:'E2001', 45:'E2001', 46:'E2007', 47:'E2001',
    48:'E2001', 49:'E2001', 50:'E2001', 51:'E2006', 52:'E2013', 53:'E2013', 54:'E2013',
    55:'E2013', 56:'E2001', 59:'E2012', 60:'E2012', 61:'E2007', 62:'E3006', 63:'E3001',
    64:'E2006', 65:'E2012', 66:'E2001', 67:'E3006', 68:'E2001', 69:'E2001', 70:'E2001',
    72:'E3006', 73:'E2008', 75:'E2006', 76:'E2012', 77:'E0002', 87:'E2001', 88:'E2001',
    89:'E2001', 95:'E2001', 96:'E2001', 97:'E2007', 99:'E2012', 100:'E2001',
}
ERRORS = {
    41:(5,20,'vec_new'), 42:(5,8,'vec_new'), 43:(5,4,'return'), 44:(5,8,'vec_len'),
    45:(5,8,'vec_len'), 46:(5,10,'vec_set_copy'), 47:(5,8,'true'), 48:(5,8,'vec_get_copy'),
    49:(5,8,'true'), 50:(5,8,'i);'), 51:(5,5,'256'), 52:(5,21,'vec_get_copy'),
    53:(5,21,'vec_get_copy'), 54:(5,21,'vec_set_copy'), 55:(5,21,'vec_get_copy'), 56:(5,8,'b);'),
    57:(5,10,'vec_try_push'), 58:(5,10,'vec_pop'), 59:(3,15,'vec_len'), 60:(3,15,'vec_get_copy'),
    64:(5,5,'18446744073709551616'), 65:(3,15,'vec_get_copy'), 66:(5,4,'return'),
    68:(5,10,'&x'), 69:(5,8,'vec_len'), 70:(5,11,'i);'), 73:(5,13,'x;'), 75:(5,8,'-1'),
    76:(5,20,'vec_new'), 77:(5,10,'&a'), 87:(5,19,'A(_)=>'), 88:(5,19,'A(n)=>'),
    89:(5,19,'A(_)=>'), 95:(5,8,'vec_new'), 96:(5,8,'vec_get_copy'), 97:(5,10,'vec_set_copy'),
    99:(5,20,'vec_new'), 100:(5,4,'return'),
}


def view(scalar=0, *, kind=0, new=0, inferred=0, length=0, get=0, put=0, shared=0, exclusive=0, locals=0, last=0):
    return dict(creates=new, inferred=inferred, lengths=length, reads=get, writes=put,
                shared=shared, exclusive=exclusive, first_kind=kind, scalar=scalar,
                locals=locals, last_kind=last, consistent=True)


VIEWS = {
    1:view(3, new=1), 2:view(1, new=1, inferred=1), 3:view(2, new=1, inferred=1, locals=1, last=7),
    4:view(3, new=1, length=1, shared=1, locals=1, last=7),
    5:view(3, length=1, shared=1), 6:view(3, length=1, exclusive=1),
    7:view(2, get=1, shared=1), 8:view(1, get=1, exclusive=1), 9:view(3, put=1, exclusive=1),
    10:view(1, get=1, put=1, shared=1, exclusive=1),
    11:view(3, length=1, shared=1, locals=2), 12:view(3, put=1, exclusive=1, locals=1, last=7),
    13:view(3, put=1, exclusive=1), 14:view(1, length=1, shared=1),
    15:view(kind=7, length=1, shared=1), 16:view(kind=6, get=1, shared=1),
    17:view(kind=6, put=1, exclusive=1), 18:view(kind=6, length=1, shared=1),
    19:view(kind=6, new=1), 20:view(put=1, exclusive=1), 21:view(get=1, shared=1),
    22:view(kind=1, put=1, exclusive=1), 23:view(kind=1, get=1, shared=1),
    24:view(kind=2, get=1, shared=1), 25:view(kind=2, length=1, shared=1),
    26:view(1, get=1, shared=1), 27:view(1, put=1, exclusive=1), 28:view(1, new=1, inferred=1),
    29:view(3, new=1, inferred=1, length=1, shared=1),
    30:view(3, get=1, put=1, exclusive=2, locals=1), 31:view(3, get=2, shared=2),
    32:view(3, get=1, shared=1), 33:view(2, get=1, shared=1), 34:view(),
    35:view(3, new=1, length=1, shared=1, locals=1, last=7),
    36:view(3, length=1, shared=1, locals=1, last=4), 37:view(3, put=1, exclusive=1, locals=1, last=5),
    38:view(kind=7, new=1), 39:view(3, new=1, inferred=1, length=1, shared=1, locals=2),
    40:view(2, put=1, exclusive=1), 61:view(1, put=1, exclusive=1),
    62:view(1, get=1, put=1, shared=1, exclusive=1, locals=1, last=7),
    63:view(1, length=1, shared=1, locals=1, last=7), 67:view(5, length=1, put=1, exclusive=2),
    71:view(1, new=2, inferred=1, locals=1, last=7), 72:view(3, length=1, put=1, exclusive=2),
    74:view(1, length=1, shared=1, locals=1), 78:view(1, length=1, get=1, shared=2),
    79:view(1, get=1, shared=1, locals=1), 80:view(1, length=1, shared=1),
    81:view(3, new=2, inferred=1), 82:view(3, get=1, shared=1), 83:view(3, put=1, exclusive=1),
    84:view(3, get=1, shared=1), 85:view(3, new=2, inferred=1, length=1, shared=1, locals=1, last=7),
    86:view(3, get=1, shared=1), 90:view(3, put=1, exclusive=1, locals=1, last=5),
    91:view(3, length=1, get=1, put=1, shared=2, exclusive=1, locals=2, last=7),
    92:view(kind=6, get=1, shared=1), 93:view(kind=6, new=1, inferred=1),
    94:view(kind=2, get=1, shared=1), 98:view(3, length=1, exclusive=1),
}

DRIVER = r"""
import compiler::resource_typed as t;
import compiler::resource_model as m;
import compiler::source as text;

type View = {
    creates:usize, inferred:usize, lengths:usize, reads:usize, writes:usize,
    shared:usize, exclusive:usize, first_kind:u8, scalar:usize,
    locals:usize, last_kind:u8, consistent:bool
};
type Output = {error:Option<t::Diagnostic>, view:Option<View>};
fn inspect(o:&t::VectorBodies)->View{
    let table=t::vector_model(o);
    let p=m::vector_view(table);
    let mut v=View{creates:0,inferred:0,lengths:0,reads:0,writes:0,
        shared:0,exclusive:0,first_kind:0,scalar:0,
        locals:t::vector_local_count(o),last_kind:0,consistent:false};
    if v.locals!=0{v.last_kind=m::type_info(p,t::vector_local(o,v.locals-1).type_id).kind;}
    let mut i=0usize;
    while i<m::vector_call_count(table){
        let c=m::vector_call(table,i);
        let call=t::vector_node(o,c.expression);
        let name=t::vector_node(o,call.left);
        if call.kind!=19 || call.index!=i || call.operator!=c.operation
            || name.kind!=20 || name.type_id!=6 || name.index!=i || name.scope!=call.scope{return v;}
        let mut storage=call.type_id;
        if c.operation==1{
            v.creates=v.creates+1;
        }else{
            let arg=t::vector_node(o,m::link(p,call.arguments.start));
            let view=m::type_info(p,arg.type_id);
            if view.kind==4{v.shared=v.shared+1;}
            else if view.kind==5{v.exclusive=v.exclusive+1;}
            else{return v;}
            storage=view.base;
            if c.operation==6 && view.kind!=5{return v;}
        }
        if m::type_info(p,storage).kind!=7{return v;}
        match m::vector_element(p,storage){
            None=>{return v;},
            Some(element)=>{
                match m::vector_of(table,element){
                    None=>{return v;},Some(id)=>{if id!=storage{return v;}},
                };
                let e=m::type_info(p,element);
                if i==0{v.first_kind=e.kind;if e.kind==0{v.scalar=element;}}
                if c.operation==1{
                    match c.element_use{
                        None=>{v.inferred=v.inferred+1;},
                        Some(u)=>{if m::use_type(p,u)!=element{return v;}},
                    };
                }else if c.operation==2{
                    if call.type_id!=5{return v;}
                    v.lengths=v.lengths+1;
                }else{
                    if !e.copyable || t::vector_node(o,m::link(p,call.arguments.start+1)).type_id!=5{return v;}
                    if c.operation==5{
                        if call.type_id!=element{return v;}
                        v.reads=v.reads+1;
                    }else if c.operation==6{
                        if call.type_id!=0 || t::vector_node(o,m::link(p,call.arguments.start+2)).type_id!=element{return v;}
                        v.writes=v.writes+1;
                    }else{return v;}
                }
            },
        };
        i=i+1;
    }
    v.consistent=true;
    return v;
}
fn main()->Output{
    let mut out=Output{error:None,view:None};
    let mut raw=vec_new::<u8>();if io_read_input(&mut raw)!=0{return out;}
    match text::from_bytes(raw){
        Err(_)=>{},Ok(s)=>{match t::analyze_vectors(s,64){
            Err(e)=>{out.error=Some(e);},
            Ok(o)=>{out.view=Some(inspect(&o));},
        };},
    };
    return out;
}
"""


def expected(i, source):
    if i in ERRORS:
        phase, code, token = ERRORS[i]
        err = dict(phase=phase, code=code, position=position(source, source.index(token.encode())))
        return protocol.returned(dict(error={'Some': err}, view={'None': True}))
    return protocol.returned(dict(error={'None': True}, view={'Some': VIEWS[i]}))


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', vector_typing_verified=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'vector-typing'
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
        path = root / f'VT-{i:02}.cappu'
        path.write_bytes(src.encode())
        code = STAGE.get(i)
        out = recorder.run([compiler, 'check', path], expected=2 if code == 'E0002' else int(code is not None))
        if re.findall(r'error\[(E[0-9]+)\]', out) != ([code] if code else []):
            raise protocol.ReferenceFailure('vector_typing_mismatch', path.stem + ': Stage 0 diagnostic changed')
        queries.append(['--input', path, '--fuel', '50000000'])
    outputs = vm_queries(recorder, compiler, manifest, isolated, queries)
    for i, (args, vm) in enumerate(zip(queries, outputs, strict=True), 1):
        path = args[1]
        native = recorder.run([copied, *args], cwd=isolated, env={**os.environ, 'PATH': ''})
        want = expected(i, path.read_bytes())
        for mode, data in [('VM', vm), ('native', native)]:
            if not protocol.exact(protocol.decode(data), want):
                raise protocol.ReferenceFailure('vector_typing_mismatch', f'{path.stem} {mode}: {data}')
        result['cases'].append(dict(id=path.stem, status='passed', input_sha256=digest(path)))
    # The query only borrows the vector model. Its owner cannot be extracted.
    bad = root / 'unseal'
    bad.mkdir()
    (bad / 'main.cappu').write_text('import compiler::resource_model as m;import compiler::resource_typed as t;'
                                   'fn leak(v:t::VectorBodies)->m::VectorTypes{return v.vectors;}fn main(){}', encoding='utf-8')
    shutil.copy2(manifest, bad / manifest.name)
    if 'error[E1012]' not in recorder.run([compiler, 'check', bad / manifest.name], expected=1):
        raise protocol.ReferenceFailure('vector_typing_mismatch', 'private model exposed')
    result.update(status='passed', vector_typing_verified=True)

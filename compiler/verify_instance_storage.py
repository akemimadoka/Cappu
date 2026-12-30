"""G5 storage identities and ordinary body types. No executable data templates."""
import json
import os
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_instance_binding import CASES as BINDING, CELL
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position
from compiler.verify_query_batch import vm_queries

PAIR = 'type Pair<A,B>={a:A,b:B};'
MARK = 'class Mark<T>{v:i32}'
CASES = [
    BINDING[0], BINDING[1], BINDING[3], BINDING[4], BINDING[5], BINDING[6],
    BINDING[12], BINDING[13],
    CELL + PAIR + 'fn f()->Pair<Cell<i32>,bool>{return Pair::<Cell<i32>,bool>{b:true,a:Cell::<i32>{v:7}};}',
    CELL + 'fn f(x:Cell<i32>)->Cell<bool>{return x;}',
    CELL + 'fn f(x:Cell<i32>)->i32{return x.v;}',
    CELL + 'fn f(x:Cell<i32>)->bool{return x.v;}',
    CELL + 'fn f()->Cell<u8>{let x:Cell<i32>=Cell::<u8>{v:1};return Cell::<u8>{v:2};}',
    MARK + 'fn f(x:Mark<bool>)->Mark<i32>{return Mark::<i32>{v:x.v};}',
    CELL + 'class Wrap<T>{v:Cell<T>}fn f(x:Wrap<u8>)->Wrap<u8>{return Wrap::<u8>{v:Cell::<u8>{v:x.v.v}};}',
    CELL + 'fn f<U:Copy>(x:U)->Cell<U>{return Cell::<U>{v:x};}',
    CELL + 'fn f<U:allow drop>(x:U)->Cell<U>{return Cell::<U>{v:x};}',
    CELL + 'fn f(x:Cell<i32>)->Cell<i32>{let y:Cell<bool>=Cell::<bool>{v:x.v};return x;}',
    CELL + 'fn g(x:Cell<i32>)->i32{return x.v;}fn f()->i32{return g(Cell::<bool>{v:true});}',
    'linear concept A{}linear concept B{}class H{}extern fn f()->H +A +B;extern fn g(x:H ~B ~A);',
    'type Empty<T>={};type E={};fn f(x:E)->Empty<u8>{return x;}',
    CELL + 'fn f(x:&Cell<i32>)->i32{return x.v;}',
    BINDING[2],
    'class Holder<T:Copy>{pub copy,value:T}fn f()->Holder<u8>{return Holder::<u8>{value:1};}',
    'type Twice<T>={a:T,b:T};'+CELL+'fn f(x:Twice<Cell<u8>>)->u8{return x.b.v;}',
    'type Alias<T>={x:T}; type Same={x:i32};fn f(x:Same)->Alias<i32>{return x;}',
    CELL + 'fn f(x:Cell<u8>)->Cell<u8>{return Cell::<u8>{v:256};}',
    'type Envelope<T>={x:T};class H{}fn f(x:Envelope<H>)->Envelope<H>{return x;}',
    'class M<T>{x:i32}class N<T>{x:i32}fn f(x:M<u8>)->N<u8>{return x;}',
    'class M<T>{x:i32}fn f(x:M<u8>)->M<u8>{return x;}',
    'fn f(v:Vec<i32>)->Vec<i32>{return v;}',
    'type Box<T>={v:Vec<T>};fn f(a:&mut Box<i32>){}',
]

DRIVER = """import compiler::resource_typed as t;
import compiler::resource_model as model;
import compiler::source as text;
type View = {
    kind:u8, copyable:bool, discardable:bool, fields:usize,
    first_kind:u8, first_id:usize, same_parameter:bool, caps:usize,
    constructors:usize, initializers:usize, projections:usize, consistent:bool
};
type Output = { error:Option<t::Diagnostic>, view:Option<View>, closed:bool };
fn observe(p:&t::BodyTypes)->View {
    let ret=t::function(p,0).result_type;
    let ty=t::type_info(p,ret);
    let mut v=View{kind:ty.kind,copyable:ty.copyable,discardable:ty.discardable,fields:ty.fields.count,
        first_kind:0,first_id:0,same_parameter:false,caps:ty.capabilities.count,
        constructors:t::constructor_count(p),initializers:t::initializer_count(p),
        projections:t::projection_count(p),consistent:true};
    if t::parameter_count(p)!=0 { v.same_parameter=t::parameter(p,0).type_id==ret; }
    if ty.fields.count!=0 {
        let id=t::field_type(p,ty.fields.start);
        v.first_kind=t::type_info(p,id).kind;
        if id<6 { v.first_id=id; }
    }
    let mut i=0usize;
    while i<ty.capabilities.count {
        if t::capability(p,ty.capabilities.start+i)!=i { v.consistent=false; }
        i=i+1;
    }
    i=0;
    while i<v.constructors {
        let c=t::constructor(p,i);
        let shape=t::type_info(p,c.type_id);
        if t::node(p,c.expression).type_id!=c.type_id { v.consistent=false; }
        let mut j=0usize;
        while j<c.initializers.count {
            let item=t::initializer(p,c.initializers.start+j);
            if item.field<shape.fields.start || item.field-shape.fields.start>=shape.fields.count
                || t::field_type(p,item.field)!=t::node(p,item.value).type_id { v.consistent=false; }
            j=j+1;
        }
        i=i+1;
    }
    return v;
}
fn main()->Output{
    let mut o=Output{error:None,view:None,closed:false};
    let mut raw=vec_new::<u8>(); if io_read_input(&mut raw)!=0{return o;}
    let mut second=vec_new::<u8>();let mut i=0usize;
    while i<vec_len(&raw){
        match vec_try_push(&mut second,vec_get_copy(&raw,i)){Some(_)=>{return o;},None=>{},};
        i=i+1;
    }
    match text::from_bytes(second){Err(_)=>{return o;},Ok(s)=>{
        match model::analyze_data_instances(s){
            Err(_)=>{o.closed=true;},Ok(m)=>{
                match t::check_instances(m,64){Err(e)=>{o.closed=e.phase==5 && e.code==10;},Ok(_)=>{},};
            },
        };
    },};
    match text::from_bytes(raw){Err(_)=>{return o;},Ok(s)=>{
        match t::analyze_data_instances(s,64){
            Err(e)=>{o.error=Some(e);},
            Ok(b)=>{o.view=Some(observe(t::data_view(&b)));},
        };
    },};
    return o;
}
"""


# Stage 0 checks the whole program. IS-22 is valid but deliberately outside
# this by-value factory. F0 markers identify its own first diagnostic.
ERRORS = {
    4: ('E2001', 5, 4, 'return'), 7: ('E2001', 5, 14, 'v:true'),
    10: ('E2001', 5, 4, 'return'), 12: ('E2001', 5, 13, 'v;}'),
    13: ('E2001', 5, 11, 'Cell<i32>='), 18: ('E2001', 5, 13, 'v};return'),
    19: ('E2001', 5, 8, 'Cell::<bool>'), 22: (None, 4, 10, '&Cell'),
    27: ('E2006', 5, 5, '256'), 29: ('E2001', 5, 4, 'return'),
    31: (None, 5, 10, 'Vec'), 32: (None, 5, 10, 'Vec'),
}


def view(**overrides):
    # The ordinary Cell<i32> constructor is the baseline observation.
    row = dict(kind=1, copyable=True, discardable=True, fields=1, first_kind=0,
               first_id=1, same_parameter=False, caps=0, constructors=1,
               initializers=1, projections=0, consistent=True)
    return {**row, **overrides}


def plain(**overrides):
    return view(constructors=0, initializers=0, **overrides)


VIEWS = {
    1: view(), 2: view(),
    3: view(first_kind=6, first_id=0, copyable=False, discardable=False),
    5: view(kind=3, fields=2),
    6: plain(kind=2, fields=0, first_id=0, same_parameter=True, caps=1, copyable=False, discardable=False),
    8: plain(same_parameter=True),
    9: view(fields=2, first_kind=1, first_id=0, constructors=2, initializers=3),
    11: plain(kind=0, fields=0, first_id=0, projections=1),
    14: view(kind=2, copyable=False, projections=1),
    15: view(kind=2, first_kind=1, first_id=0, same_parameter=True,
             copyable=False, constructors=2, initializers=2, projections=2),
    16: view(first_kind=6, first_id=0),
    17: view(first_kind=6, first_id=0, copyable=False),
    20: plain(kind=2, fields=0, first_id=0, same_parameter=True, caps=2, copyable=False, discardable=False),
    21: plain(fields=0, first_id=0, same_parameter=True),
    23: view(fields=2, first_kind=1, first_id=0, constructors=2, initializers=3),
    24: view(kind=2, first_id=3),
    25: plain(kind=0, fields=0, first_id=0, projections=2),
    26: plain(same_parameter=True),
    28: plain(first_kind=2, first_id=0, copyable=False, same_parameter=True),
    30: plain(kind=2, copyable=False, same_parameter=True),
}


def expected(index, source):
    error = current = {'None': True}
    if index in ERRORS:
        _, phase, code, marker = ERRORS[index]
        error = {'Some': dict(phase=phase, code=code, position=position(source, source.index(marker.encode())))}
    else:
        current = {'Some': VIEWS[index]}
    return protocol.returned(dict(error=error, view=current, closed=True))


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', data_instance_types_verified=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'instance-storage'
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
        path = root / f'IS-{index:02}.cappu'
        path.write_bytes(case.encode())
        code = ERRORS.get(index, (None,))[0]
        output = recorder.run([compiler, 'check', path], expected=int(code is not None))
        if code and f'error[{code}]' not in output:
            raise protocol.ReferenceFailure('instance_storage_mismatch', path.stem + ': Stage 0 diagnostic changed')
        inputs.append(path)
    args = [['--input', path, '--fuel', '50000000'] for path in inputs]
    outputs = vm_queries(recorder, compiler, manifest, standalone, args)
    for index, (path, query, vm) in enumerate(zip(inputs, args, outputs, strict=True), 1):
        native = recorder.run([copied, *query], cwd=standalone, env={**os.environ, 'PATH': ''})
        want = expected(index, path.read_bytes())
        for engine, data in [('vm', vm), ('native', native)]:
            if not protocol.exact(protocol.decode(data), want):
                raise protocol.ReferenceFailure('instance_storage_mismatch', f'{path.stem} {engine}: {data}')
        result['cases'].append(dict(id=path.stem, status='passed', input_sha256=digest(path)))
    result.update(status='passed', data_instance_types_verified=True)

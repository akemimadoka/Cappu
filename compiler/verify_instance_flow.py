"""By-value G5 instance contracts, initialization, moves and capability flow."""
import json
import os
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest, position
from compiler.verify_query_batch import vm_queries

CELL = 'type Cell<T>={v:T};'
PAIR = 'type Pair<A,B>={a:A,b:B};'
LIVE = 'linear concept Live{}class H{}'
GRANTS = 'extern fn issue()->H +Live;extern fn release(x:H ~Live);'
TICKET = LIVE + GRANTS + CELL
PACK = 'Cell::<H +Live>{v:issue()}'
TWO = 'Pair<H +Live,H +Live>'
BOTH = 'Pair::<H +Live,H +Live>'
SWAP = 'fn swap(p:' + TWO + ')->' + TWO + ' ensures ownership {return.a <- p.b;return.b <- p.a;}'
MAIN = 'fn main(){let t=' + PACK + ';'
CASES = [
    CELL + 'fn dup(x:Cell<i32>)->i32{return x.v+x.v;}',
    CELL + 'fn wrap<T>(v:T)->Cell<T>{return Cell::<T>{v:v};}',
    CELL + 'fn unwrap<T>(p:Cell<T>)->T{return p.v;}',
    CELL + 'fn id<T>(x:Cell<Cell<T>>)->Cell<Cell<T>>{return x;}',
    CELL + 'fn drop<T:allow drop>(x:Cell<T>){}',
    CELL + 'fn dup<T:Copy>(x:Cell<T>)->Cell<T>{let y=x;return x;}',
    CELL + 'class M{} fn dup(x:Cell<M>)->Cell<M>{let y=x;return x;}',
    CELL + 'class M{} fn dup(x:Cell<M>)->M{let y=x.v;return x.v;}',
    CELL + 'fn missing<T>(p:Cell<T>){}',
    CELL + 'fn dup<T>(x:Cell<T>)->Cell<T>{let y=x;return x;}',
    LIVE + CELL + 'fn id(x:Cell<H +Live>)->Cell<H +Live>{return x;}',
    LIVE + CELL + 'fn unbox(x:Cell<H +Live>)->H +Live ensures ownership {return <- x.v;}{return x.v;}',
    TICKET + MAIN + 'release(t.v);}',
    TICKET + MAIN + '}',
    TICKET + MAIN + 'release(t.v);release(t.v);}',
    TICKET + 'fn burn(p:Cell<H +Live>) ensures ownership {consume p.v ~Live;}{release(p.v);}',
    LIVE + PAIR + SWAP + '{return ' + BOTH + '{b:p.a,a:p.b};}',
    LIVE + PAIR + SWAP + '{return p;}',
    LIVE + PAIR + 'fn wrong(p:' + TWO + ')->' + TWO + '{return p;}',
    LIVE + CELL + 'fn bad(x:Cell<H +Live>)->H +Live ensures ownership {return <- x.w;}{return x.v;}',
    LIVE + CELL + 'type Twin<T>={v:T};fn f(x:Cell<H +Live>)->Twin<H +Live>{return x;}',
    LIVE + 'class Box<T>{value:T}fn f(x:Box<H +Live>)->H +Live{return x.value;}',
    CELL + 'fn f(x:Cell<i32>)->Cell<bool>{return x;}',
    CELL + 'fn f(x:&Cell<i32>)->i32{return x.v;}',
    LIVE + 'type Choice<T>=union{v:T,w:i32};fn bad(x:Choice<H +Live>)->Choice<H +Live>{return x;}',
    LIVE + 'type TBox<T>={x:H +Live,y:T};fn f(x:TBox<i32>)->TBox<i32>{return x;}',
    LIVE + CELL + 'fn f(x:Cell<Cell<H +Live>>)->H +Live{return x.v.v;}',
    TICKET + PAIR + 'fn main(){let p=' + BOTH + '{a:issue(),b:issue()};release(p.b);release(p.a);}',
    TICKET + 'fn main(){let a=' + PACK + ';let b=a;release(b.v);}',
    TICKET + 'fn main(){let a=' + PACK + ';let b=a;release(a.v);}',
    TICKET + 'fn burn(flag:bool){let t=' + PACK + ';if flag{release(t.v);}else{release(t.v);}}',
    TICKET + 'fn burn(flag:bool){let t=' + PACK + ';if flag{release(t.v);}}',
    LIVE + 'class Mark<T>{v:i32}fn f(p:Mark<H +Live>)->i32{return p.v;}',
    TICKET + MAIN + 'release(t.v);}',
    LIVE + CELL + 'fn f(p:Cell<H +Live>)->H +Live ensures ownership {return <- p;}{return p.v;}',
    TICKET + PAIR + 'fn main(){let p=' + BOTH + '{a:issue(),b:issue()};release(p.a);release(p.a);}',
    LIVE + CELL + 'fn f(p:Cell<Cell<H +Live>>)->H +Live ensures ownership {return <- p.v.v;}{return p.v.v;}',
    CELL + 'fn f<U>(x:Cell<U>)->Cell<U>{let t=x.v;return Cell::<U>{v:t};}',
]

# Separate first diagnostics. The two frontends need not choose the same
# token or check the same phase first. IF-24 is outside the by-value scope.
# IF-34 uses the same source as IF-13, with no F0 host grants.
ERRORS = {
    # Stage 0 code, marker, F0 phase, code, marker.
    7: ('E3001', 'x;}', 8, 1, 'x;}'),
    8: ('E3001', 'x.v;}', 8, 1, 'x.v;}'),
    9: ('E2009', 'fn missing', 7, 8, 'missing'),
    10: ('E3001', 'x;}', 9, 1, 'x;}'),
    14: ('E3002', 'let t=', 9, 2, 'main'),
    15: ('E3001', 't.v);}', 9, 1, 't.v);}'),
    18: ('E3004', 'return p;', 9, 4, 'return p;'),
    19: ('E2009', 'fn wrong', 7, 8, 'wrong'),
    20: ('E2009', 'x.w', 7, 3, 'w;}'),
    23: ('E2001', 'x;}', 5, 4, 'return x;'),
    24: (None, None, 4, 10, '&Cell'),
    25: ('E0002', 'x:Choice', 7, 10, 'x:Choice'),
    30: ('E3001', 'a.v);}', 9, 1, 'a.v);}'),
    32: ('E3003', 'if flag', 9, 2, 'burn'),
    34: (None, None, 9, 5, 'issue()'),
    35: ('E2009', 'p;}', 7, 4, 'p;}'),
    36: ('E3001', 'p.a);}', 9, 1, 'p.a);}'),
}


def view(inputs=0, outputs=0, routes=0, consumed=0, depth=0, slots=0, rigid=0, fresh=0, crossed=0):
    return dict(inputs=inputs, outputs=outputs, routes=routes, crossed=crossed, consumed=consumed,
                path_depth=depth, slots=slots, rigid=rigid, fresh=fresh, consistent=True)


def relay(slots=3, depth=1):
    return view(inputs=1, outputs=1, routes=1, depth=depth, slots=slots, rigid=1)


def host(slots, fresh=1):
    return view(inputs=1, outputs=1, consumed=1, slots=slots, fresh=fresh)


VIEWS = {
    1: view(), 2: relay(), 3: relay(), 4: relay(2, 2), 5: view(), 6: view(),
    11: relay(2), 12: relay(), 13: host(6),
    16: view(inputs=2, outputs=1, consumed=2, depth=1, slots=4, rigid=1),
    17: view(inputs=2, outputs=2, routes=2, crossed=2, depth=1, slots=10, rigid=2),
    21: relay(2), 22: relay(), 26: relay(2), 27: relay(4, 2), 28: host(13, 2),
    29: host(8), 31: host(8), 33: view(), 37: relay(4, 2), 38: relay(6),
}

DRIVER = """import compiler::resource_flow as flow;
import compiler::resource_moves as moves;
import compiler::resource_contracts as contracts;
import compiler::source as text;
type View = {
    inputs:usize, outputs:usize, routes:usize, crossed:usize, consumed:usize,
    path_depth:usize, slots:usize, rigid:usize, fresh:usize, consistent:bool
};
type Output = { error:Option<flow::Diagnostic>, view:Option<View>, closed:bool };
fn inspect(p:&flow::DataChecked)->View {
    let m=flow::data_moves(p);
    let mut v=View{inputs:0,outputs:0,routes:moves::route_count(m),crossed:0,consumed:0,
        path_depth:0,slots:flow::data_slot_count(p),rigid:0,fresh:0,consistent:moves::inflight_mode(m)};
    let mut i=0usize;
    while i<moves::leaf_count(m) {
        let l=moves::leaf(m,i);let mut ty=moves::signature(m,l.function).result_type;
        if l.kind==1 {
            v.inputs=v.inputs+1;ty=moves::parameter(m,l.parameter).type_id;
            v.consumed=v.consumed+l.consumed.count;
        } else {v.outputs=v.outputs+1;}
        let mut j=0usize;
        while j<l.path.count {
            let step=moves::contract_path(m,l.path.start+j);
            let fields=moves::type_info(m,ty).fields;
            if step<fields.start || step-fields.start>=fields.count {v.consistent=false;}
            ty=moves::field(m,step).type_id;j=j+1;
        }
        if ty!=l.type_id || moves::type_info(m,ty).capabilities.count==0 {v.consistent=false;}
        if l.path.count>v.path_depth {v.path_depth=l.path.count;}
        i=i+1;
    }
    i=0;
    while i<v.routes {
        let route=moves::route_info(m,i);
        let a=moves::leaf(m,route.input);let b=moves::leaf(m,route.output);
        if a.function!=route.function || b.function!=route.function || a.kind!=1 || b.kind!=2
            || moves::type_info(m,a.type_id).base!=moves::type_info(m,b.type_id).base {v.consistent=false;}
        if a.path.count==1 && b.path.count==1 && moves::contract_path(m,a.path.start)!=moves::contract_path(m,b.path.start) {
            v.crossed=v.crossed+1;
        }
        i=i+1;
    }
    i=0;
    while i<flow::data_origin_count(p) {
        let x=flow::data_origin(p,i);
        let l=moves::leaf(m,x.leaf);
        if x.kind==1 {v.rigid=v.rigid+1;if l.kind!=1 || x.function!=l.function {v.consistent=false;}}
        else {v.fresh=v.fresh+1;if x.kind!=2 || l.kind!=2 {v.consistent=false;}}
        i=i+1;
    }
    i=0;
    while i<v.slots {
        let slot=flow::data_slot(p,i);
        if moves::type_info(m,slot.type_id).capabilities.count==0 {v.consistent=false;}
        if slot.path.count!=0 && moves::field(m,flow::data_path_at(p,slot.path.start+slot.path.count-1)).type_id!=slot.type_id {v.consistent=false;}
        i=i+1;
    }
    return v;
}
fn main()->Output{
    let mut out=Output{error:None,view:None,closed:false};
    let mut raw=vec_new::<u8>();if io_read_input(&mut raw)!=0 || vec_len(&raw)<2{return out;}
    let mut grants=vec_new::<flow::Grant>();
    if vec_get_copy(&raw,0)==1 {
        match vec_try_push(&mut grants,flow::Grant{function:0,operation:1}){Some(_)=>{return out;},None=>{},};
        match vec_try_push(&mut grants,flow::Grant{function:1,operation:2}){Some(_)=>{return out;},None=>{},};
    }
    let mut a=vec_new::<u8>();let mut b=vec_new::<u8>();let mut i=1usize;
    while i<vec_len(&raw){
        let x=vec_get_copy(&raw,i);
        match vec_try_push(&mut a,x){Some(_)=>{return out;},None=>{},};
        match vec_try_push(&mut b,x){Some(_)=>{return out;},None=>{},};
        i=i+1;
    }
    match text::from_bytes(a){Err(_)=>{return out;},Ok(s)=>{
        match contracts::analyze_data_instances(s,64){
            Err(_)=>{out.closed=true;},
            Ok(c)=>{match flow::check_inflight(c,&grants){
                Err(e)=>{out.closed=e.phase==9 && e.code==10;},Ok(_)=>{},
            };},
        };
    },};
    match text::from_bytes(b){Err(_)=>{return out;},Ok(s)=>{
        match flow::analyze_data_instances(s,64,&grants){
            Err(e)=>{out.error=Some(e);},Ok(checked)=>{out.view=Some(inspect(&checked));},
        };
    },};
    return out;
}
"""


def packet(index, source):
    return bytes([int(GRANTS in source and index != 34)]) + source.encode()


def expected(index, source):
    error = current = {'None': True}
    if index in ERRORS:
        _, _, phase, code, marker = ERRORS[index]
        error = {'Some': dict(phase=phase, code=code, position=position(source, source.index(marker.encode())))}
    else:
        current = {'Some': VIEWS[index]}
    return protocol.returned(dict(error=error, view=current, closed=True))


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', data_instance_flow_verified=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'instance-flow'
    root.mkdir()
    isolated = root / 'standalone'
    isolated.mkdir()
    (root / 'main.cappu').write_text(DRIVER, encoding='utf-8')
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = isolated / binary.name
    shutil.copy2(binary, copied)
    queries = []
    for index, source in enumerate(CASES, 1):
        src = root / f'IF-{index:02}.cappu'
        src.write_bytes(source.encode())
        code, marker = ERRORS.get(index, (None, None))[:2]
        output = recorder.run([compiler, 'check', src], expected=2 if code == 'E0002' else int(code is not None))
        if code and f'{src.name}:1:{source.index(marker) + 1}: error[{code}]' not in output:
            raise protocol.ReferenceFailure('instance_flow_mismatch', src.stem + ': Stage 0 diagnostic changed')
        path = src.with_suffix('.bin')
        path.write_bytes(packet(index, source))
        queries.append(['--input', path, '--fuel', '50000000'])
    outputs = vm_queries(recorder, compiler, manifest, isolated, queries)
    for index, (source, query, vm) in enumerate(zip(CASES, queries, outputs, strict=True), 1):
        native = recorder.run([copied, *query], cwd=isolated, env={**os.environ, 'PATH': ''})
        want = expected(index, source.encode())
        for engine, data in [('vm', vm), ('native', native)]:
            if not protocol.exact(protocol.decode(data), want):
                raise protocol.ReferenceFailure('instance_flow_mismatch', f'IF-{index:02} {engine}: {data}')
        result['cases'].append(dict(id=f'IF-{index:02}', status='passed', input_sha256=digest(query[1])))

    # A static instance result cannot be lowered as an ordinary checked program.
    bad = root / 'not-executable'
    bad.mkdir()
    (bad / 'main.cappu').write_text('import compiler::resource_flow as f;'
                                    'fn leak(p:f::DataChecked)->f::Checked{return p;}fn main(){}', encoding='utf-8')
    bad_manifest = bad / 'cappu.toml'
    shutil.copy2(manifest, bad_manifest)
    rejection = recorder.run([compiler, 'check', bad_manifest], expected=1)
    if 'error[E2001]' not in rejection:
        raise protocol.ReferenceFailure('instance_flow_mismatch', 'wrong static owner rejection')
    result.update(status='passed', data_instance_flow_verified=True)

"""Verify actual per-path initialization/moves, without claiming capability conservation."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST,digest,position, QUERY_BUILD
from compiler.verify_query_batch import vm_queries

FIXTURES=ROOT/'compiler/fixtures/resource-cleanup/moves.json'
NONE={'None':True}
EMPTY=dict(found=False,reachable=False,flag=0)
CAPACITY=8
RECORD_BYTES=43
HEADER_BYTES=1+CAPACITY*RECORD_BYTES

def require(test,message):
    if not test:raise ValueError(message)

def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema']==1 and data.get('component')=='resource-moves'
            and data.get('scope')=='initialization-and-moves-only','wrong move manifest scope')
    rows=data['cases']
    require([c['id'] for c in rows]==[f'C{i}' for i in (*range(869,899),1258)]
            and len({c['name'] for c in rows})==31,'missing move fixtures')
    for c in rows:
        require(c['bits']==64 and len(c['queries'])<=CAPACITY,'bad query capacity')
        for q in c['queries']:
            require(set(q)=={'kind','at','root_kind','root','path'} and len(q['path'])<=8,'bad query fields')
    return rows

def moved_host_cases():
    """Stage 0 controls for projected writes after a whole or partial move."""
    head = 'class A{n:i32}type T={a:A,n:i32};'
    new = 'T{a:A{n:1},n:2}'
    start = 'fn f(c:bool){let mut p=' + new + ';'
    wrapped = head + 'type W={p:T};' + start + 'let mut w=W{p:p};'
    pair = ('class T{x:i32}type Pair={a:T,b:T};fn f(c:bool)->Pair{'
            'let mut p=Pair{a:T{x:1},b:T{x:1}};')
    fill = 'p.a=T{x:1};p.b=T{x:1};return p;}'
    empty = 'let l=p.a;let r=p.b;'
    root = head + 'fn f(c:bool)->i32{let mut p=' + new + ';let q=p;p.n=3;return p.n;}'
    checks = [
        (root, 'p.n='),
        (head + start + 'let q=p;p.a=A{n:2};}', 'p.a='),
        (head + start + 'if c{let q=p;}p.n=3;}', 'p.n='),
        (head + start + 'if c{let q=p;}else{let a=p.a;}p.a=A{n:2};}', 'p.a='),
        (head + start + 'let q=p.a;p.a.n=2;}', 'p.a.n='),
        (head + 'fn take(p:T)->i32{return p.n;}' + start + 'p.n=take(p);}', 'p.n='),
        (head + start + 'while c{p.n=3;let q=p;}}', 'p.n='),
        (wrapped + 'let z=w.p;w.p.a=A{n:2};}', 'w.p.a='),
        ('class A{n:i32,drop(&mut self){}}fn f(){let mut a=A{n:1};let b=a;a.n=2;}', 'a.n='),
        ('type U=union{a:i32,b:i32};' + root.replace('let q=p;', 'let u=U{a:0};let q=p;'), 'p.n='),
        (pair + 'let old=p;' + fill, 'p.a='),
        (pair + 'if c{let q=p;}else{' + empty + '}' + fill, 'p.a='),
        (pair + empty + fill, None),
        (pair + 'if c{' + empty + '}' + fill, None),
        (pair + 'if c{let l=p.a;}else{let r=p.b;}' + fill, None),
        (head + start + 'if c{let q=p.a;}p.n=3;p.a=A{n:2};let z=p;}', None),
        (head + start + 'let q=p;p=' + new + ';p.n=3;}', None),
        (head + start + 'if c{let q=p;return;}p.n=3;}', None),
        (head + start + 'while c{p.n=3;let q=p;p=' + new + ';}}', None),
        (wrapped + 'let z=w.p;w.p=z;w.p.n=3;}', None),
        (wrapped + 'let z=w.p.a;w.p.n=3;w.p.a=z;let new=w;}', None),
        (head + start + 'let q=p;(p)=' + new + ';p.n=3;}', None),
        ('type U=union{a:i32,b:i32};' + head + start + 'let u=U{a:0};let q=p;(p)=' + new + ';p.n=3;}', None),
    ]
    rows = []
    for i, (source, bad) in enumerate(checks, 1):
        queries, flags = [], []
        if bad:
            expected = dict(error=dict(phase=8, code=1, byte_offset=source.index(bad)))
        else:
            if source.startswith(pair):
                # Both paths retain the host. Check the published cleanup
                # flags as fields are refilled, including the empty host.
                for action, marker, flag in [(4, 'p.a=', int(empty + fill not in source)), (5, 'p.a=', 1), (5, 'p.b=', 2)]:
                    queries.append(dict(kind=action, at=source.index(marker), root_kind=2, root=0, path=[]))
                    flags.append(dict(found=True, reachable=True, flag=flag))
            expected = dict(queries=flags)
        rows.append(dict(id=f'MH-{i:02}', source=source, queries=queries, expected=expected))
    return rows


def encode(case):
    header=bytearray([len(case['queries'])])
    for q in case['queries']:
        header+=struct.pack('<BIBIB8I',q['kind'],q['at'],q['root_kind'],q['root'],len(q['path']),*(q['path']+[0]*(8-len(q['path']))))
    header+=bytes(HEADER_BYTES-len(header))
    return bytes(header)+case['source'].encode('utf8')

def driver(bits=64):
    fields=','.join(f'q{i}:Snapshot' for i in range(CAPACITY))
    values=','.join(f'q{i}:snapshot(&p,&raw,{i})' for i in range(CAPACITY))
    empty=','.join(f'q{i}:empty()' for i in range(CAPACITY))
    return '''import compiler::resource_moves as r;import compiler::source as text;
type Snapshot = {found:bool,reachable:bool,flag:u8};
type Output = {error:Option<r::Diagnostic>,'''+fields+'''};
fn empty()->Snapshot{return Snapshot{found:false,reachable:false,flag:0};}
fn u32_at(raw:&Vec<u8>,at:usize)->usize{return (vec_get_copy(raw,at) as usize)+(vec_get_copy(raw,at+1) as usize)*256+(vec_get_copy(raw,at+2) as usize)*65536+(vec_get_copy(raw,at+3) as usize)*16777216;}
fn snapshot(p:&r::Moves,raw:&Vec<u8>,q:usize)->Snapshot{
 if q>=(vec_get_copy(raw,0) as usize){return empty();}
 let at=1+q*43;let kind=vec_get_copy(raw,at);let offset=u32_at(raw,at+1);
 let root_kind=vec_get_copy(raw,at+5);let root=u32_at(raw,at+6);let depth=vec_get_copy(raw,at+10) as usize;
 let mut selected:Option<usize>=None;let mut i=0usize;
 while i<r::cell_count(p){let c=r::cell(p,i);match c.parent{None=>{let pl=r::place_info(p,c.place);if pl.kind==root_kind && pl.root==root{selected=Some(i);}},Some(_)=>{},};i=i+1;}
 let mut step=0usize;
 while step<depth{match selected{None=>{return empty();},Some(id)=>{selected=None;let children=r::cell(p,id).children;let field=u32_at(raw,at+11+step*4);i=0;
 while i<children.count{match r::cell(p,children.start+i).field{Some(f)=>{if f==field{selected=Some(children.start+i);}},None=>{},};i=i+1;}}};step=step+1;}
 match selected{None=>{return empty();},Some(cell)=>{i=0;while i<r::boundary_count(p){let a=r::anchor(p,i);if a.kind==kind && a.at==offset{let b=r::boundary(p,i);match r::boundary_state(p,i,cell){Some(flag)=>{return Snapshot{found:true,reachable:b.reachable,flag:flag};},None=>{return empty();},};}i=i+1;}}};
 return empty();
}
fn failure(code:u8)->Output{return Output{error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}}),'''+empty+'''};}
fn main()->Output{let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(status);}
 if vec_len(&raw)<345 || vec_get_copy(&raw,0)>8{return failure(253);}let mut i=0usize;while i<(vec_get_copy(&raw,0) as usize){if vec_get_copy(&raw,1+i*43+10)>8{return failure(253);}i=i+1;}
 let mut source=vec_new::<u8>();i=345;while i<vec_len(&raw){match vec_try_push(&mut source,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 match text::from_bytes(source){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s,'''+str(bits)+'''){Err(e)=>{return Output{error:Some(e),'''+empty+'''};},Ok(p)=>{return Output{error:None,'''+values+'''};},}}};
}'''

def expected_value(case):
    expected=case['expected'];value={f'q{i}':copy.deepcopy(EMPTY) for i in range(CAPACITY)}
    if 'error' in expected:
        e=expected['error'];value['error']={'Some':dict(phase=e['phase'],code=e['code'],position=position(case['source'].encode(),e['byte_offset']))}
    else:
        value['error']=copy.deepcopy(NONE)
        for i,q in enumerate(expected['queries']):value[f'q{i}']=copy.deepcopy(q)
    return value

def check(case,output):
    raw=protocol.decode(output)
    protocol.require_equal(case,raw,protocol.returned(expected_value(case)),'move_boundary_mismatch')
    return raw['value']

def negative_controls(case,value):
    from compiler.verify_resource_storage import scalar_paths
    count=0
    for path,old in scalar_paths(value):
        bad=copy.deepcopy(value);cursor=bad
        for key in path[:-1]:cursor=cursor[key]
        cursor[path[-1]]=not old if type(old) is bool else old+1
        try:check(case,json.dumps(protocol.returned(bad)))
        except ValueError:count+=1
        else:raise ValueError('move boundary mutation accepted: '+repr(path))
    return count

def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',initialization_and_moves_verified=False,body_ownership_verified=False,
                  capability_flow_verified=False,cleanup_verified=False,complete_acceptance=False,
                  cases=[],probes=[],mutations=0,owner_controls=[])
    root=recorder.directory/'resource-moves';root.mkdir();standalone=root/'standalone';standalone.mkdir()
    folder=root/'query';folder.mkdir();(folder/'main.cappu').write_bytes(driver().encode())
    manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8')
    target=folder/('query.exe' if os.name=='nt' else 'query');recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD])
    copied=standalone/target.name;shutil.copy2(target,copied)
    result['query']=dict(c_sha256=digest(target.with_suffix('.c')),binary_sha256=digest(copied))
    probes=protocol.decode(FIXTURES.read_text(encoding='utf8'))['probes']
    require([p['id'] for p in probes]==['witness-capacity'],'missing state witness bound probe')
    prepared=[]
    hosts = moved_host_cases()
    result['moved_hosts'] = []
    for case in [*fixtures(), *probes, *hosts]:
        folder=root/case['id'];folder.mkdir();source=folder/'input.bin';source.write_bytes(encode(case))
        if case in hosts:
            program = folder / 'input.cappu'
            program.write_bytes(case['source'].encode())
            rejected = 'error' in case['expected']
            out = recorder.run([compiler, 'check', program], expected=int(rejected))
            require(('error[E3001]' in out) == rejected, case['id'] + ': Stage 0 move verdict changed')
        prepared.append((case,source))
    vm_outputs=vm_queries(recorder,compiler,manifest,standalone,
                          [['--input',source,'--fuel','50000000'] for _,source in prepared])
    for (case,source),vm_raw in zip(prepared,vm_outputs):
        outputs=[]
        for mode in ('vm','native'):
            cmd=[compiler,'run',manifest] if mode=='vm' else [copied]
            out=vm_raw if mode=='vm' else recorder.run([*cmd,'--input',source,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''})
            value=check(case,out);outputs.append(protocol.decode(out))
            if mode=='native':result['mutations']+=negative_controls(case,value)
        require(protocol.exact(outputs[0],outputs[1]),'VM/native moves differ')
        group = 'moved_hosts' if case in hosts else 'probes' if case in probes else 'cases'
        result[group].append(dict(id=case['id'],status='passed',input_sha256=digest(source)))
    for name,imports,body,code in [
        ('scalar-backend','import compiler::c11 as c;','fn bad(p:r::Moves){let _=c::emit(&p);}','E2001'),
        ('aggregate-backend','import compiler::c11_aggregate as c;','fn bad(p:r::Moves){let _=c::emit(&p);}','E2001'),
        ('contracts-not-moves','import compiler::resource_contracts as c;','fn bad(p:c::Contracts)->r::Moves{return p;}','E2001'),
        ('private-data','','fn bad(p:&r::Moves){let _=p.data;}','E1012'),
        ('private-contracts','','fn bad(p:&r::Moves){let _=p.contracts;}','E1012'),
        ('state-not-moves','import compiler::resource_path_state as s;','fn bad(p:s::Data)->r::Moves{return p;}','E2001'),
        ('state-not-checked','import compiler::resource_path_state as s;import compiler::resource_flow as f;','fn bad(p:s::Data)->f::Checked{return p;}','E2001'),
        ('state-not-ir','import compiler::resource_path_state as s;import compiler::c11_aggregate as c;','fn bad(p:s::Data){let _=c::emit(&p);}','E2001'),
        ('private-state','import compiler::resource_path_state as s;','fn bad(p:&s::Data){let _=p.cells;}','E1012'),
    ]:
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text('import compiler::resource_moves as r;'+imports+body+'fn main(){}',encoding='utf8')
        manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8')
        target=folder/'forbidden.exe'
        for cmd in ([compiler,'check',manifest],[compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]):
            text=recorder.run(cmd,expected=1)
            require(code in text and not target.exists() and not target.with_suffix('.c').exists(),'move owner boundary failed')
        result['owner_controls'].append(name)
    # The shared engine's mutually exclusive member states also belong to the
    # registered move gate; they do not establish conditional capability flow.
    from compiler import verify_variant_state
    result['variant_state'] = {}
    verify_variant_state.accept(recorder,compiler,cc,result['variant_state'])
    result.update(status='passed',initialization_and_moves_verified=True)
    from compiler import verify_named_match_moves
    result['named_match_moves'] = {}
    verify_named_match_moves.accept(recorder, compiler, cc, result['named_match_moves'])
    from compiler import verify_cell_effects
    result['cell_effects'] = {}
    verify_cell_effects.accept(recorder, compiler, cc, result['cell_effects'])
    from compiler import verify_match_result_effects
    result['match_result_effects'] = {}
    verify_match_result_effects.accept(recorder, compiler, cc, result['match_result_effects'])

def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',required=True,type=Path);p.add_argument('--cc');p.add_argument('--output',type=Path)
    p.add_argument('--timeout',type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure('tool_missing','stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),moves_manifest_sha256=digest(FIXTURES),resource_moves={})
        accept(ctx.recorder,tool,ctx.cc,ctx.report['resource_moves'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        directory=(args.output or ROOT/'build/resource-moves'/uuid.uuid4().hex).resolve()
        report=verify.run_gates(directory,args.timeout,gates=(verify.Gate('resource-moves',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print(f"Resource moves {report['status']} (initialization/moves only): {directory/'report.json'}")
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]

if __name__=='__main__':raise SystemExit(main())

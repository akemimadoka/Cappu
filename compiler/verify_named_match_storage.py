"""Verify match snapshot/payload storage and anchors, not move/cleanup proofs."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler import verify_named_match_types as types
from compiler import verify_match_result_storage as results
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/named-match-storage.json'


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1 and data.get('component') == 'named-match-storage'
            and data.get('scope') == 'storage-not-ownership', 'wrong match storage manifest')
    rows = data['cases']; originals = {c['id']: c for c in types.fixtures()}
    require([c['id'] for c in rows] == [f'C{i}' for i in range(3000, 3019)], 'missing match storage case')
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen match storage Source changed')
        require(c['source'] == originals[c['reference_id']]['source'], 'changed prior match type Source')
    return rows


def driver():
    return r'''import compiler::resource_storage as r;
import compiler::resource_typed as typed;
import compiler::source as text;
class Writer{bytes:Vec<u8>,failed:bool}
fn put(w:&mut Writer,b:u8){if !w.failed{match vec_try_push(&mut w.bytes,b){Some(_)=>{w.failed=true;},None=>{}};}}
fn comma(w:&mut Writer,i:usize){if i!=0{put(w,44);}}
fn number(w:&mut Writer,n:usize){let mut d=1usize;while n/d>=10{d=d*10;}while d!=0&&!w.failed{put(&mut *w,((n/d)%10) as u8+48);d=d/10;}}
fn item(w:&mut Writer,n:usize){put(&mut *w,44);number(w,n);}
fn root(p:&r::Prepared,id:usize)->usize{let mut i=id;let mut more=true;while more{match r::place_info(p,i).parent{Some(parent)=>{i=parent;},None=>{more=false;}};}return i;}
fn root_at(p:&r::Prepared,id:usize)->usize{let v=r::place_info(p,root(p,id));
    if v.kind==1{return r::parameter(p,v.root).name.start;}
    if v.kind==2{return r::statement(p,r::local(p,v.root).statement).byte_offset;}
    if v.kind==3{return r::value(p,v.root).origin;}
    if v.kind==4{let a=r::payload(p,v.root).arm;match r::match_arm_syntax(p,a).binding{Some(t)=>{return t.start;},None=>{return 0;}};}
    if v.kind==5{return r::match_syntax(p,v.root).keyword.start;}return 0;
}
fn paths(w:&mut Writer,p:&r::Prepared,id:usize){put(w,91);let mut i=0usize;while i<r::place_depth(p,id){comma(w,i);
    match r::place_step(p,id,i){Some(field)=>{number(w,r::field(p,field).name.start);},None=>{w.failed=true;}};i=i+1;}put(w,93);}
fn some(p:Option<usize>,expected:usize)->bool{match p{Some(v)=>{return v==expected;},None=>{return false;}};}
fn absent(p:Option<usize>)->bool{match p{None=>{return true;},Some(_)=>{return false;}};}
fn valid(p:&r::Prepared)->bool{let mut i=0usize;
    while i<r::match_count(p){let m=r::match_info(p,i);let s=r::match_syntax(p,i);let frozen=r::place_info(p,m.storage);let n=r::node(p,m.expression);
        if m.expression!=s.expression||m.operand!=s.value||n.kind!=14||n.index!=i||n.left!=m.operand{return false;}
        if frozen.kind!=5||frozen.root!=i||!absent(frozen.parent)||frozen.path.count!=0||frozen.type_id!=r::value(p,m.operand).type_id{return false;}
        match r::value(p,m.operand).place{Some(original)=>{if r::same_place(p,original,m.storage){return false;}},None=>{return false;}};
        if root(p,m.tag)!=m.storage||r::place_depth(p,m.tag)!=1{return false;}
        match m.transfer{Some(id)=>{let b=r::boundary(p,id);if b.kind!=10||!some(b.value,m.operand)||!some(b.place,m.storage)||!absent(b.statement)||b.at!=s.keyword.start||b.scope!=r::value(p,m.expression).scope||b.function!=r::value(p,m.expression).function{return false;}},None=>{return false;}};
        match m.join{Some(id)=>{let b=r::boundary(p,id);if b.kind!=13||!some(b.value,m.expression)||!absent(b.place)||!absent(b.statement)||b.at!=s.keyword.start||b.scope!=r::value(p,m.expression).scope||b.function!=r::value(p,m.expression).function{return false;}},None=>{return false;}};
        i=i+1;
    }
    i=0;while i<r::match_arm_count(p){let a=r::match_arm(p,i);let s=r::match_arm_syntax(p,i);let m=r::match_info(p,a.owner);let scope=r::scope(p,a.scope);
        if a.scope!=s.body||scope.at!=s.pattern.start||!some(scope.parent,r::value(p,m.expression).scope)||scope.function!=r::value(p,m.expression).function{return false;}
        match a.member{Some(member)=>{if root(p,member)!=m.storage||r::place_depth(p,member)!=2{return false;}},None=>{}};
        match a.binding{Some(bound)=>{let place=r::place_info(p,bound);if place.kind!=4||!absent(place.parent)||place.path.count!=0||r::payload(p,place.root).arm!=i||r::payload_place(p,place.root)!=bound{return false;}
            if scope.members.count==0||r::member(p,scope.members.start)!=bound{return false;}
        },None=>{}};
        match a.entry{Some(id)=>{let b=r::boundary(p,id);if b.kind!=11||!some(b.value,m.operand)||!absent(b.statement)||b.at!=s.pattern.start||b.scope!=a.scope||b.function!=scope.function{return false;}
            match a.binding{Some(bound)=>{if !some(b.place,bound){return false;}},None=>{if !absent(b.place){return false;}}};
        },None=>{return false;}};
        match a.residual{Some(id)=>{let b=r::boundary(p,id);if b.kind!=12||!some(b.value,m.operand)||!some(b.place,m.storage)||!absent(b.statement)||b.at!=s.arrow.start||b.scope!=a.scope||b.function!=scope.function{return false;}},None=>{return false;}};
        i=i+1;
    }return true;
}
fn serialize(p:&r::Prepared)->u8{
    if !valid(p){return 251;}let mut w=Writer{bytes:vec_new::<u8>(),failed:false};put(&mut w,91);number(&mut w,1);put(&mut w,44);put(&mut w,91);let mut i=0usize;
    while i<r::match_count(p){comma(&mut w,i);let m=r::match_info(p,i);let s=r::match_syntax(p,i);let mut original=0usize;
        match r::value(p,m.operand).place{Some(id)=>{original=id;},None=>{return 251;}};
        put(&mut w,91);number(&mut w,s.keyword.start);item(&mut w,r::value(p,m.operand).origin);item(&mut w,r::place_info(p,m.storage).type_id);
        match r::place_step(p,m.tag,0){Some(field)=>{item(&mut w,r::field(p,field).name.start);},None=>{return 251;}};
        item(&mut w,r::place_info(p,root(p,original)).kind as usize);item(&mut w,root_at(p,original));put(&mut w,44);paths(&mut w,p,original);
        let v=r::value(p,m.expression);item(&mut w,r::scope(p,v.scope).at);item(&mut w,r::function(p,v.function).name.start);item(&mut w,10);item(&mut w,13);put(&mut w,93);i=i+1;
    }
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
    while i<r::match_arm_count(p){comma(&mut w,i);let a=r::match_arm(p,i);let s=r::match_arm_syntax(p,i);let m=r::match_info(p,a.owner);let scope=r::scope(p,a.scope);
        put(&mut w,91);number(&mut w,s.pattern.start);item(&mut w,r::match_syntax(p,a.owner).keyword.start);
        match scope.parent{Some(id)=>{item(&mut w,r::scope(p,id).at);},None=>{return 251;}};
        put(&mut w,44);match a.member{Some(id)=>{paths(&mut w,p,id);},None=>{put(&mut w,91);put(&mut w,93);}};
        match a.binding{Some(id)=>{item(&mut w,root_at(p,id));item(&mut w,r::place_info(p,id).type_id);},None=>{item(&mut w,0);item(&mut w,0);}};
        put(&mut w,44);put(&mut w,91);let mut j=0usize;while j<scope.members.count{comma(&mut w,j);number(&mut w,root_at(p,r::member(p,scope.members.start+j)));j=j+1;}
        put(&mut w,93);item(&mut w,11);item(&mut w,12);put(&mut w,93);i=i+1;
    }
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;let mut count=0usize;
    while i<r::value_count(p){let n=r::node(p,i);let v=r::value(p,i);match v.place{Some(id)=>{if r::place_info(p,root(p,id)).kind==4{
        comma(&mut w,count);put(&mut w,91);number(&mut w,n.start);item(&mut w,root_at(p,id));item(&mut w,v.type_id);item(&mut w,r::scope(p,v.scope).at);
        put(&mut w,44);paths(&mut w,p,id);put(&mut w,93);count=count+1;
    }},None=>{}};i=i+1;}
    put(&mut w,93);put(&mut w,93);if w.failed{return 252;}return io_write_output(&w.bytes);
}
fn failure(code:u8)->typed::Diagnostic{return typed::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}};}
fn main()->typed::Diagnostic{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}
    match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s,64){Err(e)=>{return e;},Ok(p)=>{
        let written=serialize(&p);if written!=0{return failure(written);}return typed::Diagnostic{phase:0,code:0,position:text::Position{byte_offset:0,line:1,column:1}};
    }};}};}
'''


def normalize(raw):
    require(type(raw) is list and len(raw) == 4 and type(raw[0]) is int and raw[0] == 1, 'wrong match storage format')
    result = {}
    for key, width, arrays, rows in [('matches', 11, {6}, raw[1]), ('arms', 9, {3, 6}, raw[2]), ('reads', 5, {4}, raw[3])]:
        require(type(rows) is list, 'wrong match storage table')
        for row in rows:
            require(type(row) is list and len(row) == width, 'wrong match storage row')
            for i, cell in enumerate(row):
                if i in arrays:
                    require(type(cell) is list and all(type(x) is int and x >= 0 for x in cell), 'wrong match storage path/member list')
                else:
                    require(type(cell) is int and cell >= 0, 'wrong match storage identity')
        require(len({r[0] for r in rows}) == len(rows), 'duplicate match storage identity')
        result[key] = sorted(rows, key=lambda r: r[0])
    return result


def controls(c, raw):
    changes = []
    for table, cell, value in [(1, 1, 0), (1, 2, 0), (1, 3, 0), (1, 4, 5), (1, 5, 0), (1, 7, 0), (1, 9, 13),
            (2, 1, 0), (2, 2, 0), (2, 3, []), (2, 4, 0), (2, 5, 0), (2, 6, []), (2, 7, 12), (2, 8, 11),
            (3, 1, 0), (3, 2, True), (3, 3, 0)]:
        bad = copy.deepcopy(raw); bad[table][0][cell] = value; changes.append((f'wrong-{table}-{cell}', bad))
    for table in (1, 2, 3):
        bad = copy.deepcopy(raw); bad[table].pop(); changes.append((f'missing-{table}', bad))
        bad = copy.deepcopy(raw); bad[table].append(copy.deepcopy(bad[table][0])); changes.append((f'duplicate-{table}', bad))
    for name, bad in changes:
        try:
            require(protocol.exact(normalize(bad), c['expected']), 'corrupt match storage output')
        except (ValueError, TypeError, IndexError, KeyError):
            continue
        raise ValueError('accepted corrupted match storage output ' + name)
    return [name for name, _ in changes]


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', storage_identities_verified=False, ownership_verified=False, cleanup_verified=False,
                  user_codegen_verified=False, cases=[], controls=[])
    root = recorder.directory / 'named-match-storage'; root.mkdir(); isolated = root / 'standalone'; isolated.mkdir()
    project = root / 'query'; project.mkdir(); (project / 'main.cappu').write_text(driver(), encoding='utf-8', newline='\n')
    manifest = project / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    binary = project / ('query.exe' if os.name == 'nt' else 'query'); recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    copied = isolated / binary.name; shutil.copy2(binary, copied)
    result.update(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(copied))
    for c in fixtures():
        folder = root / c['id']; folder.mkdir(); source = folder / 'source.cappu'; source.write_bytes(c['source'].encode()); seen = []
        for mode, cmd in [('vm', [compiler, 'run', manifest]), ('native', [copied])]:
            target = folder / (mode + '.json')
            out = recorder.run([*cmd, '--input', source, '--output', target, '--fuel', str(c['fuel'])], cwd=isolated,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            expected = dict(phase=0, code=0, position=position(c['source'].encode(), 0))
            require(protocol.exact(protocol.decode(out), protocol.returned(expected)), c['id'] + ' wrong storage diagnostic')
            raw = protocol.decode(target.read_text(encoding='utf-8'))
            require(protocol.exact(normalize(raw), c['expected']), c['id'] + ' differs from independent storage paths/anchors/scope oracle')
            seen.append(target.read_bytes())
            if mode == 'native' and c['id'] == 'C3000':
                result['controls'].extend(controls(c, raw))
        require(seen[0] == seen[1], 'VM/native storage identity bytes differ')
        result['cases'].append(dict(id=c['id'], source_sha256=digest(source), output_sha256=digest(folder / 'native.json')))
    result['result_storage'] = {}
    results.accept(recorder, compiler, cc, result['result_storage'])
    result.update(status='passed', storage_identities_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--cappu', required=True, type=Path)
    p.add_argument('--cc'); p.add_argument('--output', type=Path); p.add_argument('--timeout', type=float, default=600)
    args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error('--timeout must be positive')
    def run(ctx):
        tool = args.cappu.resolve()
        if not tool.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool), match_storage_manifest_sha256=digest(FIXTURES), named_match_storage={})
        accept(ctx.recorder, tool, ctx.cc, ctx.report['named_match_storage'])
    previous = os.environ.get('CC')
    try:
        if args.cc:
            os.environ['CC'] = args.cc
        report = verify.run_gates((args.output or ROOT / 'build/named-match-storage' / uuid.uuid4().hex).resolve(), args.timeout,
            gates=(verify.Gate('named-match-storage', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Named match storage', report['status'], '(storage/anchors only; moves/cleanup pending)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

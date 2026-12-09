"""Check result storage views from Prepared, Moves and Checked, not user execution."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler import verify_match_result_types as types
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/match-result-storage.json'
SCOPE = 'Prepared identities and arm reserve anchors; not initialized state, ownership, cleanup or execution'


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'match-result-storage' and data.get('scope') == SCOPE
            and data.get('implementation_status') == 'implemented-storage-preparation',
            'wrong result storage fixture schema')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'C{i}' for i in range(3900, 3918)], 'wrong result storage registry')
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], c['id'] + ' frozen Source changed')
    return rows


def driver(factory='prepared'):
    require(factory in {'prepared', 'moves', 'checked'}, 'unknown storage view owner')
    code = r'''import compiler::resource_storage as r;
import compiler::source as text;import compiler::resource_typed as typed;
class Writer{bytes:Vec<u8>,failed:bool}
fn put(w:&mut Writer,b:u8){if !w.failed{match vec_try_push(&mut w.bytes,b){Some(_)=>{w.failed=true;},None=>{}};}}
fn comma(w:&mut Writer,i:usize){if i!=0{put(w,44);}}
fn number(w:&mut Writer,n:usize){let mut d=1usize;while n/d>=10{d=d*10;}while d!=0&&!w.failed{put(&mut *w,((n/d)%10) as u8+48);d=d/10;}}
fn item(w:&mut Writer,n:usize){put(&mut *w,44);number(w,n);}
fn null(w:&mut Writer){put(&mut *w,110);put(&mut *w,117);put(&mut *w,108);put(w,108);}
fn optional(w:&mut Writer,n:Option<usize>){match n{Some(i)=>{number(w,i);},None=>{null(w);}};}
fn truth(w:&mut Writer,b:bool){if b{put(&mut *w,116);put(&mut *w,114);put(&mut *w,117);put(w,101);}else{put(&mut *w,102);put(&mut *w,97);put(&mut *w,108);put(&mut *w,115);put(w,101);}}
fn eq(a:Option<usize>,b:Option<usize>)->bool{match a{Some(x)=>{match b{Some(y)=>{return x==y;},None=>{return false;}};},None=>{match b{Some(_)=>{return false;},None=>{return true;}};}};}
fn root(p:&r::Prepared,id:usize)->usize{let mut i=id;let mut more=true;while more{match r::place_info(p,i).parent{Some(parent)=>{i=parent;},None=>{more=false;}};}return i;}
fn root_at(p:&r::Prepared,id:usize)->usize{let v=r::place_info(p,root(p,id));
if v.kind==1{return r::parameter(p,v.root).name.start;}if v.kind==2{return r::statement(p,r::local(p,v.root).statement).byte_offset;}
if v.kind==3{let n=r::node(p,v.root);if n.kind==14{return r::match_syntax(p,n.index).keyword.start;}return r::value(p,v.root).origin;}if v.kind==4{let mut i=0usize;while i<r::match_arm_count(p){match r::match_arm(p,i).binding{Some(place)=>{if place==root(p,id){match r::match_arm_syntax(p,i).binding{Some(t)=>{return t.start;},None=>{return 0;}};}},None=>{}};i=i+1;}return 0;}
if v.kind==5{return r::match_syntax(p,v.root).keyword.start;}return 0;}
fn result_owner(p:&r::Prepared,place:usize)->Option<usize>{let mut i=0usize;while i<r::match_count(p){
match r::match_result(p,i).place{Some(slot)=>{if root(p,place)==slot{return Some(i);}},None=>{}};i=i+1;}return None;}
fn valid(p:&r::Prepared)->bool{let mut i=0usize;let mut reserves=0usize;
while i<r::match_count(p){let m=r::match_info(p,i);let s=r::match_syntax(p,i);let v=r::value(p,m.expression);let res=r::match_result(p,i);
if m.expression!=s.expression||r::node(p,m.expression).kind!=14||r::node(p,m.expression).index!=i||r::scope(p,v.scope).function!=v.function{return false;}
match res.type_id{None=>{if res.normal{return false;}},Some(t)=>{if t!=v.type_id{return false;}}};
let mut physical=false;match res.type_id{Some(t)=>{physical=res.normal&&t!=0;},None=>{}};
match res.place{Some(slot)=>{if !physical||!eq(v.place,Some(slot)){return false;}let place=r::place_info(p,slot);
if place.kind!=3||place.root!=m.expression||!eq(place.parent,None)||place.path.count!=0||place.type_id!=v.type_id||r::same_place(p,slot,m.storage){return false;}
match r::value(p,m.operand).place{Some(operand)=>{if r::same_place(p,slot,operand){return false;}},None=>{}};
let mut j=0usize;while j<i{match r::match_result(p,j).place{Some(other)=>{if r::same_place(p,slot,other){return false;}},None=>{}};j=j+1;}
},None=>{if physical{return false;}match r::result_feature_at(p){Some(_)=>{if !eq(v.place,None){return false;}},None=>{}};}};
let mut j=0usize;while j<s.arms.count{let id=r::match_link(p,s.arms.start+j);let arm=r::match_arm(p,id);let syntax=r::match_arm_syntax(p,id);let a=r::arm_result(p,id);
if arm.owner!=i||arm.scope!=syntax.body||!eq(r::scope(p,arm.scope).parent,Some(v.scope)){return false;}
if !eq(r::scope_tail(p,arm.scope),a.value){return false;}
match a.value{Some(value)=>{let tail=r::value(p,value);if tail.scope!=arm.scope||tail.function!=v.function{return false;}
match res.place{Some(slot)=>{match tail.place{Some(source)=>{if r::same_place(p,source,slot){return false;}},None=>{}};},None=>{}};},None=>{}};
match a.reserve{Some(anchor)=>{reserves=reserves+1;let b=r::boundary(p,anchor);let mut at=syntax.arrow.start;match a.value{Some(value)=>{at=r::value(p,value).origin;},None=>{}};
if !res.normal||b.kind!=14||b.function!=v.function||b.scope!=arm.scope||!eq(b.statement,None)||!eq(b.value,a.value)||!eq(b.place,res.place)||b.at!=at{return false;}
let mut k=0usize;let mut found=false;while k<r::boundary_count(p){let exit=r::boundary(p,k);if exit.kind==2&&exit.scope==arm.scope{if k<=anchor{return false;}found=true;}k=k+1;}if !found{return false;}
},None=>{}};j=j+1;}i=i+1;}
i=0;let mut total=0usize;while i<r::boundary_count(p){if r::boundary(p,i).kind==14{total=total+1;}i=i+1;}return total==reserves;}
fn serialize(p:&r::Prepared)->u8{if !valid(p){return 251;}let mut w=Writer{bytes:vec_new::<u8>(),failed:false};put(&mut w,91);number(&mut w,1);put(&mut w,44);put(&mut w,91);
let mut i=0usize;while i<r::match_count(p){comma(&mut w,i);let m=r::match_info(p,i);let s=r::match_syntax(p,i);let res=r::match_result(p,i);
put(&mut w,91);number(&mut w,s.keyword.start);put(&mut w,44);optional(&mut w,res.type_id);put(&mut w,44);truth(&mut w,res.normal);put(&mut w,44);
match res.place{Some(slot)=>{number(&mut w,root_at(p,slot));},None=>{null(&mut w);}};item(&mut w,r::scope(p,r::value(p,m.expression).scope).at);put(&mut w,44);put(&mut w,91);
let mut j=0usize;while j<s.arms.count{comma(&mut w,j);let id=r::match_link(p,s.arms.start+j);let arm=r::match_arm_syntax(p,id);let a=r::arm_result(p,id);
put(&mut w,91);number(&mut w,arm.pattern.start);put(&mut w,44);match a.value{Some(value)=>{number(&mut w,r::value(p,value).origin);},None=>{null(&mut w);}};put(&mut w,44);
match a.value{Some(value)=>{match r::value(p,value).place{Some(place)=>{put(&mut w,91);number(&mut w,r::place_info(p,root(p,place)).kind as usize);item(&mut w,root_at(p,place));put(&mut w,93);},None=>{null(&mut w);}};},None=>{null(&mut w);}};
put(&mut w,44);let mut reserved=false;match a.reserve{Some(_)=>{reserved=true;},None=>{}};truth(&mut w,reserved);put(&mut w,93);j=j+1;}put(&mut w,93);put(&mut w,93);i=i+1;}
put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;let mut count=0usize;while i<r::value_count(p){let n=r::node(p,i);if n.kind==9{match r::value(p,i).place{Some(place)=>{match result_owner(p,place){Some(owner)=>{
comma(&mut w,count);put(&mut w,91);number(&mut w,n.start);item(&mut w,r::match_syntax(p,owner).keyword.start);put(&mut w,44);put(&mut w,91);let mut j=0usize;
while j<r::place_depth(p,place){comma(&mut w,j);match r::place_step(p,place,j){Some(field)=>{number(&mut w,r::field(p,field).name.start);},None=>{return 251;}};j=j+1;}
put(&mut w,93);put(&mut w,93);count=count+1;},None=>{}};},None=>{}};}i=i+1;}
put(&mut w,93);put(&mut w,93);if w.failed{return 252;}return io_write_output(&w.bytes);}
fn failure(code:u8)->typed::Diagnostic{return typed::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}};}
fn main()->typed::Diagnostic{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}
match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s,64){Err(e)=>{return typed::Diagnostic{phase:e.phase,code:e.code,position:e.position};},Ok(p)=>{
let written=serialize(&p);if written!=0{return failure(written);}return typed::Diagnostic{phase:0,code:0,position:text::Position{byte_offset:0,line:1,column:1}};
}};}};}
'''
    if factory == 'prepared':
        return code
    module, owner = ('resource_moves', 'Moves') if factory == 'moves' else ('resource_flow', 'Checked')
    code = code.replace('compiler::resource_storage as r', 'compiler::' + module + ' as r')
    code = code.replace('r::Prepared', 'r::' + owner).replace('r::boundary(', 'r::anchor(')
    if factory == 'checked':
        code = code.replace('match r::analyze(s,64)', 'let grants=vec_new::<r::Grant>();match r::analyze(s,64,&grants)')
    return code


def natural(x):
    return type(x) is int and x >= 0


def nullable(x):
    return x is None or natural(x)


def normalize(raw):
    require(type(raw) is list and len(raw) == 3 and type(raw[0]) is int and raw[0] == 1, 'wrong result storage output')
    require(type(raw[1]) is list and type(raw[2]) is list, 'wrong result storage tables')
    matches, projections = [], []
    for row in raw[1]:
        require(type(row) is list and len(row) == 6 and natural(row[0]) and nullable(row[1])
                and type(row[2]) is bool and nullable(row[3]) and natural(row[4]) and type(row[5]) is list,
                'wrong result storage row')
        require((row[1] is not None or not row[2])
                and ((row[3] is not None) == (row[2] and row[1] != 0)), 'inconsistent result slot')
        arms = []
        for a in row[5]:
            require(type(a) is list and len(a) == 4 and natural(a[0]) and nullable(a[1]) and type(a[3]) is bool,
                    'wrong arm result row')
            source = a[2]
            require(source is None or (type(source) is list and len(source) == 2
                    and natural(source[0]) and 1 <= source[0] <= 4 and natural(source[1])), 'wrong tail source')
            require(a[1] is not None or source is None, 'source without tail')
            arms.append(dict(at=a[0], tail_at=a[1], source=None if source is None else dict(kind=source[0], at=source[1]), reserve=a[3]))
        require(len({a['at'] for a in arms}) == len(arms), 'duplicate result arm')
        matches.append(dict(at=row[0], type_id=row[1], normal=row[2], slot_at=row[3], scope_at=row[4], arms=sorted(arms, key=lambda a: a['at'])))
    for row in raw[2]:
        require(type(row) is list and len(row) == 3 and natural(row[0]) and natural(row[1])
                and type(row[2]) is list and len(row[2]) > 0 and all(natural(x) for x in row[2]), 'wrong result projection')
        projections.append(dict(at=row[0], slot_at=row[1], path=row[2]))
    for rows in (matches, projections):
        require(len({r['at'] for r in rows}) == len(rows), 'duplicate result identity')
        rows.sort(key=lambda r: r['at'])
    return dict(matches=matches, projections=projections)


def expected_data(c):
    data = copy.deepcopy(c['expected'])
    for rows in (data['matches'], data['projections']):
        rows.sort(key=lambda r: r['at'])
    for m in data['matches']:
        m['arms'].sort(key=lambda a: a['at'])
    return data


def controls(case, raw):
    changes = []
    for label, col, value in [('keyword', 0, 0), ('type', 1, True), ('normal', 2, False), ('slot', 3, None), ('scope', 4, 0)]:
        bad = copy.deepcopy(raw); bad[1][0][col] = value; changes.append((label, bad))
    for label, col, value in [('arm', 0, 0), ('tail', 1, None), ('source', 2, [5, 0]), ('reserve', 3, False)]:
        bad = copy.deepcopy(raw); bad[1][0][5][0][col] = value; changes.append((label, bad))
    for label, table in [('match', raw[1]), ('arm', raw[1][0][5])]:
        bad = copy.deepcopy(raw); target = bad[1] if label == 'match' else bad[1][0][5]
        target.pop(); changes.append(('missing-' + label, bad))
        bad = copy.deepcopy(raw); target = bad[1] if label == 'match' else bad[1][0][5]
        target.append(copy.deepcopy(table[0])); changes.append(('duplicate-' + label, bad))
    for label, bad in changes:
        try:
            require(protocol.exact(normalize(bad), expected_data(case)), 'corrupted result storage')
        except (ValueError, TypeError, KeyError, IndexError):
            continue
        raise ValueError('accepted corrupted result storage ' + label)
    return [label for label, _ in changes]


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', result_storage_verified=False, initialized_state_verified=False,
                  ownership_verified=False, cleanup_verified=False, user_execution_verified=False,
                  checked_views_verified=False, cases=[], moves_cases=[], checked_cases=[], controls=[], guards=[])
    root = recorder.directory / 'match-result-storage'; root.mkdir(); isolated = root / 'standalone'; isolated.mkdir()
    def build(name, code):
        project = root / name; project.mkdir(); (project / 'main.cappu').write_text(code, encoding='utf8', newline='\n')
        manifest = project / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf8')
        binary = project / (name + ('.exe' if os.name == 'nt' else ''))
        recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
        native = isolated / binary.name; binary.replace(native)
        return manifest, native
    result.update(fixture_sha256=digest(FIXTURES))
    for factory in ('prepared', 'moves', 'checked'):
        manifest, native = build(factory, driver(factory))
        result[factory + '_binary_sha256'] = digest(native)
        if factory == 'prepared':
            result['binary_sha256'] = digest(native)
        for c in fixtures():
            folder = root / (factory + '-' + c['id']); folder.mkdir(); source = folder / 'source.cappu'; source.write_bytes(c['source'].encode()); seen = []
            error = c['expected'].get('error'); e = error or dict(phase=0, code=0, byte_offset=0)
            expected = dict(phase=e['phase'], code=e['code'], position=position(source.read_bytes(), e['byte_offset']))
            for mode, cmd in [('vm', [compiler, 'run', manifest]), ('native', [native])]:
                target = folder / (mode + '.json')
                out = recorder.run([*cmd, '--input', source, '--output', target, '--fuel', '50000000'], cwd=isolated,
                                   env={**os.environ, 'PATH': ''} if mode == 'native' else None)
                require(protocol.exact(protocol.decode(out), protocol.returned(expected)), factory + ' ' + c['id'] + ' wrong storage diagnostic: ' + out)
                require(target.exists() == (not error), factory + ' ' + c['id'] + ' wrong output presence')
                if error:
                    seen.append(None); continue
                raw = protocol.decode(target.read_text(encoding='utf8'))
                require(protocol.exact(normalize(raw), expected_data(c)), factory + ' ' + c['id'] + ' differs from frozen storage oracle')
                seen.append(raw)
                if mode == 'native' and c['id'] == 'C3900':
                    result['controls'].extend(factory + ':' + label for label in controls(c, raw))
            require(protocol.exact(seen[0], seen[1]), factory + ' ' + c['id'] + ' VM/native storage differs')
            key = 'cases' if factory == 'prepared' else factory + '_cases'
            result[key].append(dict(id=c['id'], status='passed', source_sha256=digest(source)))
    guard_manifest, guard = build('guard', types.guard_driver())
    for c in fixtures():
        if 'error' in c['expected']:
            continue
        at = c['source'].encode().index(b'match '); expected = types.guard_expected(at)
        for mode, cmd in [('vm', [compiler, 'run', guard_manifest]), ('native', [guard])]:
            out = recorder.run([*cmd, '--input', root / ('prepared-' + c['id']) / 'source.cappu', '--fuel', '100000000'], cwd=isolated,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            require(protocol.exact(protocol.decode(out), protocol.returned(expected)), c['id'] + ' result factory guard differs')
        result['guards'].append(c['id'])
    result.update(status='passed', result_storage_verified=True, checked_views_verified=True)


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
        ctx.report.update(compiler_sha256=digest(tool), match_result_storage={})
        accept(ctx.recorder, tool, ctx.cc, ctx.report['match_result_storage'])
    previous = os.environ.get('CC')
    try:
        if args.cc:
            os.environ['CC'] = args.cc
        report = verify.run_gates((args.output or ROOT / 'build/match-result-storage' / uuid.uuid4().hex).resolve(), args.timeout,
                                 gates=(verify.Gate('match-result-storage', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Match result storage', report['status'], '(identities/reserve only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

"""Check ordinary match-result types and normal completion, not ownership or execution."""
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
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/match-result-types.json'
SCOPE = 'ordinary-types-and-normal-completion-not-ownership-or-execution'


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'match-result-types' and data.get('scope') == SCOPE,
            'wrong match result fixture schema')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'C{i}' for i in range(3800, 3840)], 'wrong result type case registry')
    for case in rows:
        require(hashlib.sha256(case['source'].encode()).hexdigest() == case['source_sha256'],
                case['id'] + ' frozen Source changed')
    return rows


def driver():
    return r'''import compiler::resource_typed as r;
import compiler::source as text;
class Writer{bytes:Vec<u8>,failed:bool}
fn put(w:&mut Writer,b:u8){if !w.failed{match vec_try_push(&mut w.bytes,b){Some(_)=>{w.failed=true;},None=>{}};}}
fn number(w:&mut Writer,n:usize){let mut d=1usize;while n/d>=10{d=d*10;}while d!=0&&!w.failed{put(&mut *w,((n/d)%10) as u8+48);d=d/10;}}
fn item(w:&mut Writer,n:usize){put(&mut *w,44);number(w,n);}
fn comma(w:&mut Writer,i:usize){if i!=0{put(w,44);}}
fn truth(w:&mut Writer,b:bool){if b{put(&mut *w,116);put(&mut *w,114);put(&mut *w,117);put(w,101);}else{put(&mut *w,102);put(&mut *w,97);put(&mut *w,108);put(&mut *w,115);put(w,101);}}
fn null(w:&mut Writer){put(&mut *w,110);put(&mut *w,117);put(&mut *w,108);put(w,108);}
fn serialize(p:&r::BodyTypes)->u8{
    let mut w=Writer{bytes:vec_new::<u8>(),failed:false};put(&mut w,91);number(&mut w,1);put(&mut w,44);put(&mut w,91);
    let mut i=0usize;while i<r::match_count(p){comma(&mut w,i);let m=r::match_info(p,i);let s=r::match_syntax(p,i);let v=r::match_result(p,i);
        if m.expression!=s.expression||r::expression_normal(p,m.expression)!=v.normal{return 251;}
        put(&mut w,91);number(&mut w,s.keyword.start);item(&mut w,m.type_id);put(&mut w,44);
        match v.type_id{Some(id)=>{number(&mut w,id);},None=>{null(&mut w);}};
        put(&mut w,44);truth(&mut w,v.normal);put(&mut w,93);i=i+1;}
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
    while i<r::local_count(p){comma(&mut w,i);let l=r::local(p,i);put(&mut w,91);
        number(&mut w,r::statement(p,l.statement).byte_offset);item(&mut w,l.type_id);put(&mut w,93);i=i+1;}
    put(&mut w,93);put(&mut w,93);if w.failed{return 252;}return io_write_output(&w.bytes);
}
fn failure(code:u8)->r::Diagnostic{return r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}};}
fn main()->r::Diagnostic{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}
    match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(source)=>{match r::analyze(source,64){
        Err(e)=>{return e;},Ok(p)=>{let written=serialize(&p);if written!=0{return failure(written);}
            return r::Diagnostic{phase:0,code:0,position:text::Position{byte_offset:0,line:1,column:1}};}
    };}};
}
'''


def guard_driver():
    return r'''import compiler::source as text;import compiler::resource_types as s;
import compiler::resource_typed as t;import compiler::resource_model as m;
import compiler::resource_storage as p;import compiler::resource_contracts as c;import compiler::resource_flow as f;
import compiler::resource_path_state as states;import compiler::resource_moves as moves;
type D = {phase:u8,code:u8,at:usize};type Out = {signature:D,prepared:D,direct:D,raw:D,moved:D,explicit:D,checked:D,contracts:D};
fn source(bytes:&Vec<u8>)->Option<text::Source>{let mut b=vec_new::<u8>();let mut i=0usize;
while i<vec_len(bytes){match vec_try_push(&mut b,vec_get_copy(bytes,i)){Some(_)=>{return None;},None=>{}};i=i+1;}
match text::from_bytes(b){Ok(s)=>{return Some(s);},Err(_)=>{return None;}};}
fn ok()->D{return D{phase:0,code:0,at:0};}fn bad()->D{return D{phase:255,code:255,at:0};}
fn signature(bytes:&Vec<u8>)->D{match source(bytes){None=>{return bad();},Some(x)=>{match s::analyze(x){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return ok();}};}};}
fn prepared(bytes:&Vec<u8>)->D{match source(bytes){None=>{return bad();},Some(x)=>{match t::analyze(x,64){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(body)=>{match p::prepare(body){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return ok();}};}};}};}
fn raw(bytes:&Vec<u8>)->D{match source(bytes){None=>{return bad();},Some(x)=>{match t::analyze(x,64){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(body)=>{match p::prepare(body){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(p)=>{match states::check(&p){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return ok();}};}};}};}};}
fn direct(bytes:&Vec<u8>,mode:u8)->D{match source(bytes){None=>{return bad();},Some(x)=>{match m::analyze_results(x){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(model)=>{match c::resolve(model,64){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(p)=>{
if mode==0{return ok();}if mode==1{match moves::check(p){Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return ok();}};}
else{let grants=vec_new::<f::Grant>();match f::check(p,&grants){Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return ok();}};}
}};}};}};}
fn contracts(bytes:&Vec<u8>)->D{match source(bytes){None=>{return bad();},Some(x)=>{match c::analyze(x,64){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return ok();}};}};}
fn checked(bytes:&Vec<u8>)->D{match source(bytes){None=>{return bad();},Some(x)=>{let grants=vec_new::<f::Grant>();match f::analyze(x,64,&grants){
Err(e)=>{return D{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return ok();}};}};}
fn main()->Out{let mut b=vec_new::<u8>();let _=io_read_input(&mut b);
return Out{signature:signature(&b),prepared:prepared(&b),direct:direct(&b,0),raw:raw(&b),moved:direct(&b,1),explicit:direct(&b,2),checked:checked(&b),contracts:contracts(&b)};}
'''


def normalize(raw):
    require(type(raw) is list and len(raw) == 3 and type(raw[0]) is int and raw[0] == 1,
            'wrong match result output schema')
    matches, locals_ = raw[1:]
    require(type(matches) is list and type(locals_) is list, 'wrong match result tables')
    result = {'matches': [], 'locals': []}
    for row in matches:
        require(type(row) is list and len(row) == 4
                and all(type(v) is int and v >= 0 for v in row[:2])
                and (row[2] is None or (type(row[2]) is int and row[2] >= 0))
                and type(row[3]) is bool and (row[2] is not None or not row[3]),
                'wrong match result row')
        result['matches'].append(dict(keyword_byte_offset=row[0], receiver_type=row[1],
                                      result_type=row[2], normal=row[3]))
    for row in locals_:
        require(type(row) is list and len(row) == 2 and all(type(v) is int and v >= 0 for v in row),
                'wrong local type row')
        result['locals'].append(dict(declaration_byte_offset=row[0], type_id=row[1]))
    for key, identity in [('matches', 'keyword_byte_offset'), ('locals', 'declaration_byte_offset')]:
        require(len({r[identity] for r in result[key]}) == len(result[key]), 'duplicate result/local identity')
        result[key].sort(key=lambda r: r[identity])
    return result


def expected_data(case):
    wanted = copy.deepcopy(case['expected'])
    wanted['matches'].sort(key=lambda r: r['keyword_byte_offset'])
    wanted['locals'].sort(key=lambda r: r['declaration_byte_offset'])
    return wanted


def check(case, stdout, target):
    error = case['expected'].get('error')
    e = error or dict(phase=0, code=0, byte_offset=0)
    wanted = dict(phase=e['phase'], code=e['code'], position=position(case['source'].encode(), e['byte_offset']))
    require(protocol.exact(protocol.decode(stdout), protocol.returned(wanted)), case['id'] + ' wrong result type diagnostic')
    require(target.exists() == (not error), case['id'] + ' wrong result output presence')
    if error:
        return None
    raw = protocol.decode(target.read_text(encoding='utf8'))
    require(protocol.exact(normalize(raw), expected_data(case)), case['id'] + ' differs from frozen result type/normal/local oracle')
    return raw


def controls(case, raw):
    changes = []
    for name, column, value in [('keyword', 0, 0), ('receiver', 1, 0),
                                ('result-type', 2, 0), ('normal', 3, False),
                                ('boolean-type', 2, True), ('missing-type', 2, None)]:
        bad = copy.deepcopy(raw); bad[1][0][column] = value; changes.append((name, bad))
    for name, table in [('match', 1), ('local', 2)]:
        if raw[table]:
            bad = copy.deepcopy(raw); bad[table].pop(); changes.append(('missing-' + name, bad))
            bad = copy.deepcopy(raw); bad[table].append(copy.deepcopy(bad[table][0])); changes.append(('duplicate-' + name, bad))
    for name, bad in changes:
        try:
            require(protocol.exact(normalize(bad), expected_data(case)), 'mutated match result witness')
        except (ValueError, IndexError, TypeError, KeyError):
            continue
        raise ValueError('accepted corrupted result type output: ' + name)
    return [name for name, _ in changes]


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', ordinary_result_types_verified=False,
                  ownership_verified=False, user_execution_verified=False, cases=[], controls=[], guards=[])
    root = recorder.directory / 'match-result-types'; root.mkdir()
    isolated = root / 'standalone'; isolated.mkdir()
    project = root / 'query'; project.mkdir()
    (project / 'main.cappu').write_text(driver(), encoding='utf8', newline='\n')
    manifest = project / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf8', newline='\n')
    binary = project / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    native = isolated / binary.name
    binary.replace(native)
    result['query'] = dict(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(native))
    for case in fixtures():
        folder = root / case['id']; folder.mkdir()
        source = folder / 'source.cappu'; source.write_bytes(case['source'].encode())
        observed = []
        for mode, cmd in [('vm', [compiler, 'run', manifest]), ('native', [native])]:
            target = folder / (mode + '.json')
            stdout = recorder.run([*cmd, '--input', source, '--output', target, '--fuel', '50000000'],
                                  cwd=isolated, env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            observed.append(check(case, stdout, target))
        require(protocol.exact(observed[0], observed[1]), case['id'] + ' VM/native result views differ')
        if case['id'] == 'C3800':
            result['controls'].extend(controls(case, observed[1]))
        result['cases'].append(dict(id=case['id'], status='passed', source_sha256=digest(source),
                                    output_sha256=None if observed[1] is None else digest(folder / 'native.json')))
    guard_project = root / 'guard'; guard_project.mkdir()
    (guard_project / 'main.cappu').write_text(guard_driver(), encoding='utf8', newline='\n')
    guard_manifest = guard_project / 'cappu.toml'
    guard_manifest.write_text(manifest.read_text(encoding='utf8'), encoding='utf8', newline='\n')
    guard_binary = guard_project / native.name
    recorder.run([compiler, 'build', guard_manifest, '-o', guard_binary, '--cc', cc, *QUERY_BUILD])
    guard_native = isolated / ('guard' + native.suffix); guard_binary.replace(guard_native)
    for case in (c for c in fixtures() if c['id'] in {'C3800', 'C3801', 'C3805', 'C3812', 'C3825', 'C3836'}):
        at = case['source'].encode().index(b'match ')
        expected = guard_expected(at)
        for mode, cmd in [('vm', [compiler, 'run', guard_manifest]), ('native', [guard_native])]:
            stdout = recorder.run([*cmd, '--input', root / case['id'] / 'source.cappu', '--fuel', '50000000'],
                                  cwd=isolated, env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            require(protocol.exact(protocol.decode(stdout), protocol.returned(expected)),
                    case['id'] + ' result owner factory boundary differs')
        result['guards'].append(case['id'])
    result.update(status='passed', ordinary_result_types_verified=True)


def guard_expected(at):
    return {name: dict(phase=phase, code=10 if phase else 0, at=at if phase else 0)
            for name, phase in [('signature', 2), ('prepared', 0), ('direct', 0), ('raw', 0),
                                ('moved', 0), ('explicit', 0), ('checked', 0), ('contracts', 0)]}


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', required=True, type=Path)
    p.add_argument('--cc'); p.add_argument('--output', type=Path); p.add_argument('--timeout', type=float, default=600)
    args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error('--timeout must be positive')
    def run(ctx):
        tool = args.cappu.resolve()
        if not tool.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool), fixture_sha256=digest(FIXTURES), match_result_types={})
        accept(ctx.recorder, tool, ctx.cc, ctx.report['match_result_types'])
    previous = os.environ.get('CC')
    try:
        if args.cc:
            os.environ['CC'] = args.cc
        report = verify.run_gates((args.output or ROOT / 'build/match-result-types' / uuid.uuid4().hex).resolve(), args.timeout,
                                 gates=(verify.Gate('match-result-types', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Match ordinary result types', report['status'], '(not ownership or user execution)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

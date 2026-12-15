"""Ordinary in-flight path states; no Moves/Checked or execution claim."""
import argparse
import hashlib
import json
import os
import struct
from pathlib import Path
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/variants/inflight-state.json'
KEYS = ('value', 'pending', 'source', 'created', 'retired', 'consumed', 'selection', 'members', 'source_moved')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data['schema']) is int and data['schema'] == 1 and data['scope'] == 'inflight-path-state-only', 'wrong state scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(4730, 4744)], 'missing state cases')
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
        require(type(c['reachable']) is bool and len(c['rows']) <= 8, 'invalid boundary prior')
        require(set(c['focus']) == {'kind', 'at'} and all(type(x) is int for x in c['focus'].values())
                and c['focus']['kind'] in (1, 3, 5) and 0 <= c['focus']['at'] < len(c['source'].encode()), 'invalid focus boundary')
        for r in c['rows']:
            require(set(r) == set(KEYS) and all(type(r[k]) is int and r[k] >= 0 for k in KEYS), 'invalid state row')
            require(r['pending'] in (0, 1, 2, 255) and r['source'] in (0, 1, 2, 255), 'invalid storage state')
            require(r['created'] in (0, 1) and r['retired'] == 0 and r['consumed'] in (0, 1)
                    and r['source_moved'] in (0, 1) and r['selection'] in (0, 2) and r['members'] in (0, 1), 'invalid transfer prior')
        e = c['error']
        require(e is None or (set(e) == {'phase', 'code', 'at'} and all(type(x) is int for x in e.values())
                             and e['phase'] == 8 and e['code'] == 1 and 0 <= e['at'] < len(c['source'].encode())), 'invalid move rejection')
    return cases


def expected(c):
    e = c['error'] or dict(phase=0, code=0, at=0)
    out = dict(**e, guarded=True, requires_mode=True, reachable=c['reachable'] if c['error'] is None else False,
               count=len(c['rows']))
    out.update({f'r{i}': c['rows'][i] if i < len(c['rows']) else dict.fromkeys(KEYS, 0) for i in range(8)})
    return out


def check(c, raw):
    actual = protocol.decode(raw)
    require(protocol.exact(actual, protocol.returned(expected(c))), c['id'] + ' in-flight states differ: ' + str(actual))
    return actual['value']


def driver():
    fields = ','.join(f'r{i}:Row' for i in range(8))
    blanks = ','.join(f'r{i}:blank()' for i in range(8))
    fill = ''.join(f'if n>{i}{{o.r{i}=row(&p,&d,b,{i});}}' for i in range(8))
    return '''import compiler::source as text;import compiler::resource_storage as r;
import compiler::resource_model as model;import compiler::resource_typed as typed;import compiler::parser as parser;
import compiler::resource_path_state as paths;import std::result as result;
type Row = {value:usize,pending:u8,source:u8,created:usize,retired:usize,consumed:usize,selection:u8,members:usize,source_moved:usize};
type Out = {phase:u8,code:u8,at:usize,guarded:bool,requires_mode:bool,reachable:bool,count:usize,'''+fields+'''};
fn blank()->Row{return Row{value:0,pending:0,source:0,created:0,retired:0,consumed:0,selection:0,members:0,source_moved:0};}
fn empty(phase:u8,code:u8,at:usize)->Out{return Out{phase:phase,code:code,at:at,guarded:false,requires_mode:false,reachable:false,count:0,'''+blanks+'''};}
fn prepared(s:text::Source)->result::Result<r::Prepared,typed::Diagnostic>{
match model::analyze_results(s){Err(e)=>{return result::err::<r::Prepared,typed::Diagnostic>(typed::Diagnostic{phase:e.phase,code:e.code,position:e.position});},Ok(m)=>{
match typed::check(m,64){Err(e)=>{return result::err::<r::Prepared,typed::Diagnostic>(e);},Ok(b)=>{return r::prepare(b);}};}};}
fn flag(d:&paths::Data,b:usize,cell:usize)->u8{match paths::boundary_state(d,b,cell){Some(n)=>{return n;},None=>{return 255;}};}
fn effects(d:&paths::Data,range:parser::Range,cell:usize,kind:u8)->usize{let mut count=0usize;let mut i=0usize;while i<range.count{let e=paths::effect(d,range.start+i);if e.cell==cell&&e.kind==kind{count=count+1;}i=i+1;}return count;}
fn row(p:&r::Prepared,d:&paths::Data,b:usize,id:usize)->Row{let x=r::inflight(p,id);let v=r::value(p,x.value);let cell=paths::place_cell(d,x.place);let mut source=255u8;let mut moved=0usize;
match v.place{Some(old)=>{if old!=x.place{source=flag(d,b,paths::place_cell(d,old));moved=effects(d,paths::value_effects(d,x.value),paths::place_cell(d,old),2);}},None=>{},};
let mut selection=0u8;let mut members=0usize;let mut i=0usize;while i<paths::union_count(d){let u=paths::union_info(d,i);let root=paths::root_info(d,u.root);if root.kind==3&&root.index==x.value{selection=paths::selection_at(d,b,i);let mut j=0usize;let mut bit=1usize;while j<u.members.count{if paths::member_at(d,b,i,j){members=members+bit;}bit=bit*2;j=j+1;}}i=i+1;}
return Row{value:v.origin,pending:flag(d,b,cell),source:source,created:effects(d,paths::value_effects(d,x.value),cell,1),retired:effects(d,paths::value_effects(d,x.value),cell,2),consumed:effects(d,paths::value_effects(d,x.consumer),cell,2),selection:selection,members:members,source_moved:moved};}
fn inspect(p:r::Prepared,kind:u8,at:usize)->Out{let mut guarded=false;match paths::check(&p){Err(e)=>{guarded=e.phase==8&&e.code==10;},Ok(_)=>{guarded=r::inflight_count(&p)==0;}};
match paths::check_inflight(&p){Err(e)=>{let mut o=empty(e.phase,e.code,e.position.byte_offset);o.guarded=guarded;return o;},Ok(d)=>{
let mut b=r::boundary_count(&p);let mut i=0usize;while i<r::boundary_count(&p){let x=r::boundary(&p,i);if x.kind==kind&&x.at==at{if b!=r::boundary_count(&p){return empty(255,2,at);}b=i;}i=i+1;}
if b==r::boundary_count(&p){return empty(255,1,at);}let n=r::inflight_count(&p);if n>8{return empty(255,3,n);}let mut o=empty(0,0,0);o.guarded=guarded;o.reachable=paths::boundary(&d,b).reachable;o.count=n;'''+fill+'''return o;}};}
fn main()->Out{let mut bytes=vec_new::<u8>();if io_read_input(&mut bytes)!=0||vec_len(&bytes)<5{return empty(255,4,0);}let kind=vec_get_copy(&bytes,0);let mut at=0usize;let mut bit=1usize;let mut i=1usize;while i<5{at=at+(vec_get_copy(&bytes,i) as usize)*bit;bit=bit*256;i=i+1;}
let mut input=vec_new::<u8>();while i<vec_len(&bytes){match vec_try_push(&mut input,vec_get_copy(&bytes,i)){Some(_)=>{return empty(255,5,0);},None=>{},};i=i+1;}
match text::from_bytes(input){Err(_)=>{return empty(255,6,0);},Ok(s)=>{match prepared(s){Err(e)=>{return empty(e.phase,e.code,e.position.byte_offset);},Ok(p)=>{
let mut needs=false;match paths::check_inflight(&p){Err(e)=>{needs=e.phase==8&&e.code==10;},Ok(_)=>{},};
match r::with_inflight(p){Err(e)=>{return empty(e.phase,e.code,e.position.byte_offset);},Ok(q)=>{let mut out=inspect(q,kind,at);out.requires_mode=needs;return out;}};}};}};}
'''


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', scope='inflight-path-state-only', path_states_verified=False,
                  checked_identity_capabilities_verified=False, user_execution_verified=False, cases=[])
    root = recorder.directory / 'inflight-state'; root.mkdir()
    (root / 'main.cappu').write_text(driver(), encoding='utf-8')
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\nstd=' + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    standalone = root / 'standalone'; standalone.mkdir(); native = standalone / binary.name; binary.replace(native)
    for c in fixtures():
        source = root / (c['id'] + '.bin')
        source.write_bytes(struct.pack('<BI', c['focus']['kind'], c['focus']['at']) + c['source'].encode())
        seen = []
        for mode, cmd in [('vm', [compiler, 'run', manifest]), ('native', [native])]:
            raw = recorder.run([*cmd, '--input', source, '--fuel', '200000000'], cwd=standalone,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            seen.append(check(c, raw))
        require(protocol.exact(*seen), c['id'] + ' VM/native differ')
        result['cases'].append(dict(id=c['id'], status='passed'))
    result.update(status='passed', path_states_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    def run(ctx):
        if not args.cappu.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report['inflight_state'] = {}
        accept(ctx.recorder, args.cappu.resolve(), ctx.cc, ctx.report['inflight_state'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('inflight-state', run, tools=('cc',)),), complete_acceptance=False)
    print('inflight-state ' + report['status'] + ' (path states only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

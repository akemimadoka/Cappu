"""Prepared in-flight positions; no initialization, moves or execution claim."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/variants/inflight-storage.json'
ROW_KEYS = ('value', 'consumer', 'ordinal', 'field', 'scope', 'source_kind', 'new_place', 'root_ok', 'scope_ok', 'lookup_ok', 'distinct')
FLAGS = ROW_KEYS[6:]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data['scope'] == 'prepared-positions-only' and type(data['schema']) is int and data['schema'] == 1, 'wrong in-flight storage scope')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'C{i}' for i in range(4720, 4729)], 'missing storage cases')
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen storage source changed')
        require(len(c['rows']) <= 8, 'query capacity exceeded')
        require(type(c['added']) is int and c['added'] >= 0, 'invalid added count')
        for row in c['rows']:
            require(set(row) == set(ROW_KEYS), 'invalid storage row keys')
            require(all(type(row[k]) is bool for k in FLAGS), 'invalid storage row flags')
            require(all(type(row[k]) is int and row[k] >= 0 for k in ROW_KEYS[:6]), 'invalid storage row IDs')
            require(all(row[k] for k in FLAGS[1:]), 'weakened storage prior')
        require(c['added'] == sum(r['new_place'] for r in c['rows']), 'added count differs from new positions')
    return rows


def blank():
    return {k: False if k in ('new_place', 'root_ok', 'scope_ok', 'lookup_ok', 'distinct') else 0 for k in ROW_KEYS}


def expected(case):
    rows = case['rows']
    out = dict(phase=0, code=0, at=0, count=len(rows), added=case['added'], mode=True, legacy_empty=True, stable=True,
               path_phase=8 if rows else 0, path_code=10 if rows else 0, path_at=rows[0]['value'] if rows else 0)
    out.update({f'r{i}': copy.deepcopy(rows[i]) if i < len(rows) else blank() for i in range(8)})
    return out


def check(case, raw):
    actual = protocol.decode(raw)
    require(protocol.exact(actual, protocol.returned(expected(case))), case['id'] + ' prepared in-flight rows differ: ' + str(actual))
    return actual['value']


def driver():
    fields = ','.join(f'r{i}:Row' for i in range(8))
    init = ','.join(f'r{i}:blank()' for i in range(8))
    fill = ''.join(f'if n>{i}{{o.r{i}=row(&p,{i});}}' for i in range(8))
    return '''import compiler::source as text;import compiler::resource_storage as r;
import compiler::resource_model as model;import compiler::resource_typed as typed;
import compiler::resource_path_state as paths;import std::result as result;
type Row = {value:usize,consumer:usize,ordinal:usize,field:usize,scope:usize,source_kind:u8,new_place:bool,root_ok:bool,scope_ok:bool,lookup_ok:bool,distinct:bool};
type Out = {phase:u8,code:u8,at:usize,count:usize,added:usize,mode:bool,legacy_empty:bool,stable:bool,path_phase:u8,path_code:u8,path_at:usize,'''+fields+'''};
fn blank()->Row{return Row{value:0,consumer:0,ordinal:0,field:0,scope:0,source_kind:0,new_place:false,root_ok:false,scope_ok:false,lookup_ok:false,distinct:false};}
fn empty(phase:u8,code:u8,at:usize)->Out{return Out{phase:phase,code:code,at:at,count:0,added:0,mode:false,legacy_empty:false,stable:false,path_phase:0,path_code:0,path_at:0,'''+init+'''};}
fn prepared(s:text::Source)->result::Result<r::Prepared,typed::Diagnostic>{
match model::analyze_results(s){Err(e)=>{return result::err::<r::Prepared,typed::Diagnostic>(typed::Diagnostic{phase:e.phase,code:e.code,position:e.position});},Ok(m)=>{
match typed::check(m,64){Err(e)=>{return result::err::<r::Prepared,typed::Diagnostic>(e);},Ok(b)=>{return r::prepare(b);}};}};}
fn row(p:&r::Prepared,id:usize)->Row{let x=r::inflight(p,id);let v=r::value(p,x.value);let slot=r::place_info(p,x.place);
let mut k=0u8;let mut different=true;match v.place{Some(old)=>{k=r::place_info(p,old).kind;different=old!=x.place;},None=>{},};
let mut f=0usize;match x.field{Some(field)=>{f=r::field(p,field).name.start+1;},None=>{},};
let mut root=slot.kind==3&&slot.root==x.value&&slot.path.count==0&&slot.type_id==v.type_id;match slot.parent{Some(_)=>{root=false;},None=>{},};
let mut lookup=false;match r::inflight_for_value(p,x.value){Some(i)=>{lookup=i==id;},None=>{},};match r::inflight_for_value(p,r::value_count(p)){Some(_)=>{lookup=false;},None=>{},};
let mut distinct=true;let mut i=0usize;while i<id{if r::inflight(p,i).place==x.place{distinct=false;}i=i+1;}
return Row{value:v.origin,consumer:r::value(p,x.consumer).origin,ordinal:x.ordinal,field:f,scope:r::scope(p,x.scope).at,source_kind:k,new_place:different,root_ok:root,scope_ok:x.scope==v.scope&&r::scope(p,x.scope).function==v.function&&r::value(p,x.consumer).function==v.function,lookup_ok:lookup,distinct:distinct};}
fn inspect(p:r::Prepared,before:usize)->Out{let n=r::inflight_count(&p);if n>8{return empty(255,1,n);}let mut o=empty(0,0,0);o.count=n;o.added=r::place_count(&p)-before;o.mode=r::inflight_mode(&p);'''+fill+'''
match paths::check(&p){Err(e)=>{o.path_phase=e.phase;o.path_code=e.code;o.path_at=e.position.byte_offset;},Ok(_)=>{},};
let count=r::place_count(&p);match r::with_inflight(p){Err(e)=>{return empty(e.phase,e.code,e.position.byte_offset);},Ok(q)=>{o.stable=r::inflight_count(&q)==n&&r::place_count(&q)==count;}};return o;}
fn main()->Out{let mut b=vec_new::<u8>();if io_read_input(&mut b)!=0{return empty(255,2,0);}match text::from_bytes(b){Err(_)=>{return empty(255,3,0);},Ok(s)=>{
match prepared(s){Err(e)=>{return empty(e.phase,e.code,e.position.byte_offset);},Ok(p)=>{let before=r::place_count(&p);let legacy=!r::inflight_mode(&p)&&r::inflight_count(&p)==0;
match r::with_inflight(p){Err(e)=>{return empty(e.phase,e.code,e.position.byte_offset);},Ok(q)=>{let mut o=inspect(q,before);o.legacy_empty=legacy;return o;}};}};}};}
'''


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', scope='prepared-positions-only', prepared_positions_verified=False, initialization_and_moves_verified=False, user_execution_verified=False, cases=[])
    root = recorder.directory / 'inflight-storage'
    root.mkdir()
    (root / 'main.cappu').write_text(driver(), encoding='utf-8')
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\nstd=' + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    isolated = root / 'standalone'
    isolated.mkdir()
    native = isolated / binary.name
    binary.replace(native)
    for case in fixtures():
        source = root / (case['id'] + '.bin')
        source.write_bytes(case['source'].encode())
        values = []
        for mode, command in [('vm', [compiler, 'run', manifest]), ('native', [native])]:
            raw = recorder.run([*command, '--input', source, '--fuel', '200000000'], cwd=isolated, env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            values.append(check(case, raw))
        require(protocol.exact(*values), case['id'] + ' VM/native differ')
        result['cases'].append(dict(id=case['id'], status='passed'))
    result.update(status='passed', prepared_positions_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)

    def run(ctx):
        ctx.report['inflight_storage'] = {}
        accept(ctx.recorder, args.cappu.resolve(), ctx.cc, ctx.report['inflight_storage'])

    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('inflight-storage', run, tools=('cc',)),), complete_acceptance=False)
    print('inflight-storage ' + report['status'] + ' (positions only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

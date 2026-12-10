"""Verify match member selection and move snapshots, without capability/codegen claims."""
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
from compiler import verify_named_match_storage as storage
from compiler import verify_named_match_types as types
from compiler import verify_match_result_moves as results
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/named-match-moves.json'


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1 and data.get('component') == 'named-match-moves'
            and data.get('scope') == 'initialization-moves-not-capability-flow', 'wrong match move manifest')
    rows = data['cases']; ids = [*range(3100, 3117), *range(3120, 3129), *range(3140, 3150)]
    require([c['id'] for c in rows] == [f'C{i}' for i in ids], 'missing match move cases')
    originals = {c['id']: c for c in types.fixtures()}
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen move Source changed')
        if 'reference_id' in c:
            require(c['source'] == originals[c['reference_id']]['source'], 'changed original type Source')
    return rows


def driver():
    prefix = storage.driver().split('fn root(')[0].replace('resource_storage as r', 'resource_moves as r')
    return prefix + r'''
fn flag(p:&r::Moves,b:usize,place:usize)->usize{match r::boundary_state(p,b,r::place_cell(p,place)){Some(v)=>{return v as usize;},None=>{return 255;}};}
fn anchor(p:Option<usize>)->usize{match p{Some(v)=>{return v;},None=>{return 18446744073709551615usize;}};}
fn reach(w:&mut Writer,p:&r::Moves,b:usize){if r::boundary(p,b).reachable{put(w,116);put(w,114);put(w,117);put(w,101);}else{put(w,102);put(w,97);put(w,108);put(w,115);put(w,101);}}
fn scope_exit(p:&r::Moves,scope:usize)->usize{let mut i=0usize;while i<r::boundary_count(p){let b=r::anchor(p,i);if b.kind==2&&b.scope==scope{return i;}i=i+1;}return r::boundary_count(p);}
fn descendant(p:&r::Moves,scope:usize,parent:usize)->bool{let mut current=Some(scope);while true{match current{None=>{return false;},Some(id)=>{if id==parent{return true;}current=r::scope(p,id).parent;}};}}
fn valid(p:&r::Moves)->bool{
    let mut i=0usize;let mut count=0usize;
    while i<r::match_count(p){let span=r::match_cases(p,i);if span.start!=count{return false;}count=count+span.count;
        let mut j=0usize;while j<span.count{let c=r::match_case(p,span.start+j);if c.owner!=i||r::match_arm(p,c.arm).owner!=i{return false;}j=j+1;}i=i+1;}
    if count!=r::match_case_count(p){return false;}
    i=0;while i<r::match_arm_count(p){let a=r::match_arm(p,i);let m=r::match_info(p,a.owner);let mut b=0usize;
        while b<r::boundary_count(p){let point=r::anchor(p,b);
            if r::boundary(p,b).reachable&&point.kind<10&&point.function==r::scope(p,a.scope).function&&descendant(p,point.scope,a.scope){
                if flag(p,b,m.storage)!=0{return false;}
            }b=b+1;
        }i=i+1;
    }return true;
}
fn serialize(p:&r::Moves)->u8{
    if !valid(p){return 251;}let mut w=Writer{bytes:vec_new::<u8>(),failed:false};put(&mut w,91);number(&mut w,1);put(&mut w,44);put(&mut w,91);let mut i=0usize;
    while i<r::match_count(p){comma(&mut w,i);let m=r::match_info(p,i);let t=anchor(m.transfer);let j=anchor(m.join);let mut original=0usize;
        match r::value(p,m.operand).place{Some(id)=>{original=id;},None=>{return 251;}};
        if t>=r::boundary_count(p)||j>=r::boundary_count(p){return 251;}
        put(&mut w,91);number(&mut w,r::match_syntax(p,i).keyword.start);put(&mut w,44);reach(&mut w,p,t);put(&mut w,44);reach(&mut w,p,j);
        item(&mut w,flag(p,t,original));item(&mut w,flag(p,t,m.storage));item(&mut w,flag(p,j,m.storage));put(&mut w,93);i=i+1;
    }
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
    while i<r::match_arm_count(p){comma(&mut w,i);let a=r::match_arm(p,i);let m=r::match_info(p,a.owner);let e=anchor(a.entry);let d=anchor(a.residual);let x=scope_exit(p,a.scope);
        if e>=r::boundary_count(p)||d>=r::boundary_count(p)||x>=r::boundary_count(p){return 251;}
        put(&mut w,91);number(&mut w,r::match_arm_syntax(p,i).pattern.start);put(&mut w,44);reach(&mut w,p,e);put(&mut w,44);reach(&mut w,p,d);put(&mut w,44);reach(&mut w,p,x);
        let mut binding_entry=0usize;let mut binding_exit=0usize;
        match a.binding{Some(place)=>{binding_entry=flag(p,e,place);binding_exit=flag(p,x,place);},None=>{}};
        item(&mut w,binding_entry);item(&mut w,flag(p,d,m.storage));item(&mut w,binding_exit);put(&mut w,44);
        put(&mut w,116);put(&mut w,114);put(&mut w,117);put(&mut w,101);put(&mut w,93);i=i+1;
    }
    put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
    while i<r::match_case_count(p){comma(&mut w,i);let c=r::match_case(p,i);put(&mut w,91);number(&mut w,r::match_syntax(p,c.owner).keyword.start);
        item(&mut w,r::field(p,r::tag_case(p,c.case_id).member).name.start);item(&mut w,r::match_arm_syntax(p,c.arm).pattern.start);put(&mut w,44);
        if c.reachable{put(&mut w,116);put(&mut w,114);put(&mut w,117);put(&mut w,101);}else{put(&mut w,102);put(&mut w,97);put(&mut w,108);put(&mut w,115);put(&mut w,101);}
        put(&mut w,93);i=i+1;
    }
    put(&mut w,93);put(&mut w,93);if w.failed{return 252;}return io_write_output(&w.bytes);
}
fn failure(code:u8)->r::Diagnostic{return r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}};}
fn main()->r::Diagnostic{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}
    match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s,64){Err(e)=>{return e;},Ok(p)=>{
        let written=serialize(&p);if written!=0{return failure(written);}return r::Diagnostic{phase:0,code:0,position:text::Position{byte_offset:0,line:1,column:1}};
    }};}};}
'''


def normalize(raw):
    require(type(raw) is list and len(raw) == 4 and type(raw[0]) is int and raw[0] == 1, 'wrong match move format')
    result = {}
    for key, width, booleans, rows in [('matches', 6, {1, 2}, raw[1]), ('arms', 8, {1, 2, 3, 7}, raw[2]), ('cases', 4, {3}, raw[3])]:
        require(type(rows) is list, 'wrong match move table')
        for row in rows:
            require(type(row) is list and len(row) == width, 'wrong match move row')
            for i, value in enumerate(row):
                require(type(value) is (bool if i in booleans else int) and (i in booleans or value >= 0), 'wrong match move field')
        identities = [(r[0], r[1]) if key == 'cases' else r[0] for r in rows]
        require(len(set(identities)) == len(rows), 'duplicate match move identity')
        result[key] = sorted(rows, key=lambda r: (r[0], r[1]) if key == 'cases' else (r[0],))
    return result


def controls(c, raw):
    changes = []
    for table, cell, value in [(1, 1, False), (1, 2, True), (1, 3, 2), (1, 4, 0),
            (2, 1, False), (2, 2, False), (2, 3, True), (2, 4, 0), (2, 5, 0), (2, 7, False),
            (3, 1, 0), (3, 2, 0), (3, 3, False), (1, 3, False)]:
        bad = copy.deepcopy(raw); bad[table][0][cell] = value; changes.append((f'wrong-{table}-{cell}-{type(value).__name__}', bad))
    for table in (1, 2, 3):
        bad = copy.deepcopy(raw); bad[table].pop(); changes.append((f'missing-{table}', bad))
        bad = copy.deepcopy(raw); bad[table].append(copy.deepcopy(bad[table][0])); changes.append((f'duplicate-{table}', bad))
    for name, bad in changes:
        try:
            require(protocol.exact(normalize(bad), c['expected']['data']), 'corrupted move observation')
        except (ValueError, TypeError, KeyError, IndexError):
            continue
        raise ValueError('accepted corrupted match move output ' + name)
    return [name for name, _ in changes]


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', match_initialization_and_moves_verified=False, capability_flow_verified=False,
                  cleanup_execution_verified=False, user_codegen_verified=False, cases=[], controls=[])
    root = recorder.directory / 'named-match-moves'; root.mkdir(); isolated = root / 'standalone'; isolated.mkdir()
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
            e = c['expected'].get('error', dict(phase=0, code=0, byte_offset=0))
            expected = dict(phase=e['phase'], code=e['code'], position=position(c['source'].encode(), e['byte_offset']))
            require(protocol.exact(protocol.decode(out), protocol.returned(expected)), c['id'] + ' wrong match move diagnostic')
            require(target.exists() == ('data' in c['expected']), 'wrong move observation output presence')
            raw = None
            if 'data' in c['expected']:
                raw = protocol.decode(target.read_text(encoding='utf-8'))
                require(protocol.exact(normalize(raw), c['expected']['data']), c['id'] + ' differs from independent member/move oracle')
                if mode == 'native' and c['id'] == 'C3100':
                    result['controls'].extend(controls(c, raw))
            seen.append((protocol.decode(out), raw))
        require(protocol.exact(seen[0], seen[1]), 'VM/native move decisions differ')
        result['cases'].append(dict(id=c['id'], source_sha256=digest(source), output_sha256=digest(folder / 'native.json') if raw else None))
    from compiler import verify_named_match_cleanup_views
    result['cleanup_views'] = {}
    verify_named_match_cleanup_views.accept(recorder, compiler, cc, result['cleanup_views'])
    result['result_moves'] = {}
    results.accept(recorder, compiler, cc, result['result_moves'])
    result.update(status='passed', match_initialization_and_moves_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--cappu', required=True, type=Path)
    p.add_argument('--cc'); p.add_argument('--output', type=Path); p.add_argument('--timeout', type=float, default=900)
    args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error('--timeout must be positive')
    def run(ctx):
        tool = args.cappu.resolve()
        if not tool.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool), match_moves_manifest_sha256=digest(FIXTURES), named_match_moves={})
        accept(ctx.recorder, tool, ctx.cc, ctx.report['named_match_moves'])
    previous = os.environ.get('CC')
    try:
        if args.cc:
            os.environ['CC'] = args.cc
        report = verify.run_gates((args.output or ROOT / 'build/named-match-moves' / uuid.uuid4().hex).resolve(), args.timeout,
            gates=(verify.Gate('named-match-moves', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Named match moves', report['status'], '(capability flow and user codegen pending)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

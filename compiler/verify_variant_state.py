"""Actual union member/initialization analysis; conditional capability flow is separate."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_resource_moves as moves
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/state.json'
EMPTY = dict(found=False, reachable=False, initialized=0, present=0, selection=0, members=0)


def fixtures():
    d = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    moves.require(type(d.get('schema')) is int and d['schema'] == 1
        and d.get('component') == 'variant-path-state' and d.get('range') == 'C1800-C1849', 'wrong union state manifest')
    rows = d['cases']
    moves.require([c['id'] for c in rows] == [f'C{i}' for i in range(1800, 1836)]
        and len({c['name'] for c in rows}) == 36, 'incomplete union state matrix')
    for c in rows:
        moves.require(type(c['bits']) is int and c['bits'] == 64 and len(c['queries']) <= 8, 'invalid observer capacity')
        for q in c['queries']:
            moves.require(set(q) == {'kind', 'at', 'root_kind', 'root', 'path'} and len(q['path']) <= 8
                and all(type(x) is int and x >= 0 for x in [q['kind'], q['at'], q['root_kind'], q['root'], *q['path']]), 'wrong union state query')
    return rows


def driver():
    fields = ','.join(f'q{i}:Snapshot' for i in range(8))
    empty = ','.join(f'q{i}:empty()' for i in range(8))
    values = ','.join(f'q{i}:snapshot(&p,&data,&raw,{i})' for i in range(8))
    return '''import compiler::resource_path_state as r;import compiler::resource_storage as storage;import compiler::source as text;
type Snapshot = {found:bool,reachable:bool,initialized:u8,present:u8,selection:u8,members:usize};
type Output = {error:Option<r::Diagnostic>,'''+fields+'''};
fn empty()->Snapshot{return Snapshot{found:false,reachable:false,initialized:0,present:0,selection:0,members:0};}
fn u32_at(raw:&Vec<u8>,at:usize)->usize{return (vec_get_copy(raw,at) as usize)+(vec_get_copy(raw,at+1) as usize)*256+(vec_get_copy(raw,at+2) as usize)*65536+(vec_get_copy(raw,at+3) as usize)*16777216;}
fn snapshot(p:&storage::Prepared,data:&r::Data,raw:&Vec<u8>,q:usize)->Snapshot{
 if q>=(vec_get_copy(raw,0) as usize){return empty();}let at=1+q*43;let kind=vec_get_copy(raw,at);let offset=u32_at(raw,at+1);let root_kind=vec_get_copy(raw,at+5);let root=u32_at(raw,at+6);let depth=vec_get_copy(raw,at+10) as usize;
 let mut selected:Option<usize>=None;let mut i=0usize;let mut root_id=r::root_count(data);
 while i<r::root_count(data){let x=r::root_info(data,i);if x.kind==root_kind && x.index==root{root_id=i;}i=i+1;}
 i=0;while i<r::cell_count(data){let c=r::cell(data,i);match c.parent{None=>{let pl=storage::place_info(p,c.place);if pl.kind==root_kind && pl.root==root{selected=Some(i);}},Some(_)=>{},};i=i+1;}
 let mut step=0usize;while step<depth{match selected{None=>{return empty();},Some(id)=>{selected=None;let children=r::cell(data,id).children;let field=u32_at(raw,at+11+step*4);i=0;while i<children.count{match r::cell(data,children.start+i).field{Some(f)=>{if f==field{selected=Some(children.start+i);}},None=>{},};i=i+1;}}};step=step+1;}
 let mut fact:Option<usize>=None;i=0;while i<r::union_count(data){let f=r::union_info(data,i);if f.root==root_id && f.path.count==depth{let mut same=true;step=0;while step<depth{if r::path_at(data,f.path.start+step)!=u32_at(raw,at+11+step*4){same=false;}step=step+1;}if same{fact=Some(i);}}i=i+1;}
 match selected{None=>{return empty();},Some(cell)=>{i=0;while i<r::boundary_count(data){let a=storage::boundary(p,i);if a.kind==kind && a.at==offset{let b=r::boundary(data,i);let mut initialized=0u8;match r::boundary_state(data,i,cell){Some(flag)=>{initialized=flag;},None=>{return empty();},};let mut selection=0u8;let mut mask=0usize;match fact{Some(id)=>{selection=r::selection_at(data,i,id);let count=r::union_info(data,id).members.count;let mut bit=1usize;step=0;while step<count{if r::member_at(data,i,id,step){mask=mask+bit;}if step+1<count{bit=bit*2;}step=step+1;}},None=>{},};return Snapshot{found:true,reachable:b.reachable,initialized:initialized,present:r::presence_at(data,i,cell),selection:selection,members:mask};}i=i+1;}}};return empty();
}
fn failure(code:u8)->Output{return Output{error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}}),'''+empty+'''};}
fn main()->Output{let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(status);}if vec_len(&raw)<345 || vec_get_copy(&raw,0)>8{return failure(253);}let mut source=vec_new::<u8>();let mut i=345usize;while i<vec_len(&raw){match vec_try_push(&mut source,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 match text::from_bytes(source){Err(_)=>{return failure(254);},Ok(s)=>{match storage::analyze(s,64){Err(e)=>{return Output{error:Some(r::Diagnostic{phase:e.phase,code:e.code,position:e.position}),'''+empty+'''};},Ok(p)=>{match r::check(&p){Err(e)=>{return Output{error:Some(e),'''+empty+'''};},Ok(data)=>{return Output{error:None,'''+values+'''};},}},}}};
}'''


def padded_cases():
    prefix = 'fn padding(){let unrelated=0;}\n'
    selected = {'C1804', 'C1808', 'C1809', 'C1810', 'C1811', 'C1812', 'C1813', 'C1831', 'C1832'}
    rows = []
    for original in fixtures():
        if original['id'] not in selected:
            continue
        case = copy.deepcopy(original)
        case.update(id='padded-'+original['id'], name='unrelated-function-before-'+original['name'], source=prefix+original['source'])
        for q in case['queries']:
            q['at'] += len(prefix)
            if q['root_kind'] in (2, 3):
                q['root'] += 1
        if 'error' in case['expected']:
            case['expected']['error']['byte_offset'] += len(prefix)
        rows.append(case)
    return rows


def expected_value(case):
    value = {f'q{i}': copy.deepcopy(EMPTY) for i in range(8)}
    e = case['expected']
    if 'error' in e:
        x = e['error']
        value['error'] = {'Some': dict(phase=x['phase'], code=x['code'], position=position(case['source'].encode(), x['byte_offset']))}
    else:
        value['error'] = {'None': True}
        for i, q in enumerate(e['queries']):
            value[f'q{i}'] = copy.deepcopy(q)
    return value


def check(case, raw):
    actual = protocol.decode(raw)
    protocol.require_equal(case, actual, protocol.returned(expected_value(case)), 'union_member_state_mismatch')
    return actual['value']


def wide_driver():
    return '''import compiler::resource_path_state as r;import compiler::resource_storage as storage;import compiler::source as text;
type Output = {error:Option<r::Diagnostic>,selected:u8,low:bool,high:bool,count:usize,initialized:u8,present:u8};
fn failure(e:r::Diagnostic)->Output{return Output{error:Some(e),selected:0,low:false,high:false,count:0,initialized:0,present:0};}
fn u32_at(raw:&Vec<u8>,at:usize)->usize{return (vec_get_copy(raw,at) as usize)+(vec_get_copy(raw,at+1) as usize)*256+(vec_get_copy(raw,at+2) as usize)*65536+(vec_get_copy(raw,at+3) as usize)*16777216;}
fn main()->Output{let mut raw=vec_new::<u8>();let code=io_read_input(&mut raw);if code!=0 || vec_len(&raw)<345{return failure(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}});}let mut bytes=vec_new::<u8>();let mut i=345usize;while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return failure(r::Diagnostic{phase:255,code:252,position:text::Position{byte_offset:0,line:1,column:1}});},};i=i+1;}
 match text::from_bytes(bytes){Err(_)=>{return failure(r::Diagnostic{phase:255,code:254,position:text::Position{byte_offset:0,line:1,column:1}});},Ok(s)=>{match storage::analyze(s,64){Err(e)=>{return failure(r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},Ok(p)=>{match r::check(&p){Err(e)=>{return failure(e);},Ok(data)=>{
 let root=u32_at(&raw,7);let offset=u32_at(&raw,2);let kind=vec_get_copy(&raw,1);let mut fact:Option<usize>=None;let mut selected:Option<usize>=None;i=0;
 while i<r::union_count(&data){let f=r::union_info(&data,i);let x=r::root_info(&data,f.root);if x.kind==2 && x.index==root && f.path.count==0{fact=Some(i);}i=i+1;}
 i=0;while i<r::cell_count(&data){let c=r::cell(&data,i);match c.parent{None=>{let pl=storage::place_info(&p,c.place);if pl.kind==2 && pl.root==root{selected=Some(i);}},Some(_)=>{},};i=i+1;}
 match selected{Some(cell)=>{match fact{Some(f)=>{i=0;while i<r::boundary_count(&data){let a=storage::boundary(&p,i);if a.kind==kind && a.at==offset{return Output{error:None,selected:r::selection_at(&data,i,f),low:r::member_at(&data,i,f,0),high:r::member_at(&data,i,f,69),count:r::union_info(&data,f).members.count,initialized:r::state_at(&data,r::boundary(&data,i).states.start+cell-r::function_cells(&data,a.function).start),present:r::presence_at(&data,i,cell)};}i=i+1;}},None=>{},};},None=>{},};
 return failure(r::Diagnostic{phase:255,code:253,position:text::Position{byte_offset:0,line:1,column:1}});
 },};},};},};
}'''


def expected_probe(case):
    value = dict(error={'None': True}, selected=0, low=False, high=False, count=0, initialized=0, present=0)
    if 'error' in case['expected']:
        e = case['expected']['error']
        value['error'] = {'Some': dict(phase=e['phase'], code=e['code'], position=position(case['source'].encode(), e['byte_offset']))}
    else:
        value.update(case['expected'])
    return protocol.returned(value)


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', union_member_state_verified=False, capability_flow_verified=False,
        cleanup_verified=False, user_union_codegen_verified=False, cases=[], mutations=0)
    root = recorder.directory / 'variant-state'
    root.mkdir()
    isolated = root / 'standalone'
    isolated.mkdir()
    project = root / 'query'
    project.mkdir()
    (project / 'main.cappu').write_text(driver(), encoding='utf-8', newline='\n')
    manifest = project / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8', newline='\n')
    binary = project / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    copied = isolated / binary.name
    shutil.copy2(binary, copied)
    result['query'] = dict(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(copied))
    from compiler.verify_resource_storage import scalar_paths
    for case in [*fixtures(), *padded_cases()]:
        folder = root / case['id']
        folder.mkdir()
        source = folder / 'input.bin'
        source.write_bytes(moves.encode(case))
        values = []
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            raw = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=isolated,
                env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            value = check(case, raw)
            values.append(protocol.decode(raw))
            (folder / (mode + '.json')).write_text(raw, encoding='utf-8', newline='\n')
            if mode == 'native':
                for path, old in scalar_paths(value):
                    bad = copy.deepcopy(value)
                    cursor = bad
                    for key in path[:-1]:
                        cursor = cursor[key]
                    cursor[path[-1]] = not old if type(old) is bool else old + 1
                    try:
                        check(case, json.dumps(protocol.returned(bad)))
                    except ValueError:
                        result['mutations'] += 1
                    else:
                        raise ValueError('union state mutation accepted: ' + repr(path))
        moves.require(protocol.exact(values[0], values[1]), 'VM/native union state differs')
        result['cases'].append(dict(id=case['id'], status='passed', input_sha256=digest(source), output_sha256=digest(folder / 'native.json')))
    probes = protocol.decode(FIXTURES.read_text(encoding='utf-8'))['probes']
    moves.require([p['id'] for p in probes] == ['seventy-member-transfer', 'seventy-member-branch',
        'union-occurrence-budget', 'union-path-depth-budget'], 'missing width / budget probes')
    wide = root / 'wide-query'
    wide.mkdir()
    (wide / 'main.cappu').write_text(wide_driver(), encoding='utf-8', newline='\n')
    m = wide / 'cappu.toml'
    m.write_text(manifest.read_text(encoding='utf-8'), encoding='utf-8', newline='\n')
    b = wide / ('wide.exe' if os.name == 'nt' else 'wide')
    recorder.run([compiler, 'build', m, '-o', b, '--cc', cc, *QUERY_BUILD])
    standalone = isolated / b.name
    shutil.copy2(b, standalone)
    result['wide_query'] = dict(c_sha256=digest(b.with_suffix('.c')), binary_sha256=digest(standalone))
    result['probes'] = []
    for case in probes:
        folder = root / case['id']
        folder.mkdir()
        queries = [dict(kind=case['kind'], at=case['at'], root_kind=2, root=case['root'], path=[])] if 'kind' in case else []
        source = folder / 'input.bin'
        source.write_bytes(moves.encode(dict(source=case['source'], queries=queries)))
        expected = expected_probe(case)
        for mode in ('vm', 'native'):
            command = [compiler, 'run', m] if mode == 'vm' else [standalone]
            raw = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=isolated,
                env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            protocol.require_equal(case, protocol.decode(raw), expected, 'wide_union_state_mismatch')
            (folder / (mode + '.json')).write_text(raw, encoding='utf-8', newline='\n')
        result['probes'].append(dict(id=case['id'], status='passed', input_sha256=digest(source), output_sha256=digest(folder / 'native.json')))
    from compiler import verify_variant_state_scale
    result['function_scale'] = {}
    verify_variant_state_scale.accept(recorder, compiler, cc, result['function_scale'])
    result.update(status='passed', union_member_state_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--cc')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    def run(ctx):
        compiler = args.cappu.resolve()
        ctx.report.update(compiler_sha256=digest(compiler), variant_state_manifest_sha256=digest(FIXTURES), variant_state={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['variant_state'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/variant-state' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('variant-state', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Union member state', report['status'], '(not conditional capability flow)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

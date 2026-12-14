"""Check finite constructors and closed writes separately from resource obligations."""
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
from compiler import verify_scalar_reference as protocol
from compiler import verify_resource_storage as storage
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD

FIXTURES = ROOT/'compiler/fixtures/variants/tagged-constructors.json'
NONE = {'None': True}
ZERO = dict(phase=0, code=0, at=0)
TAG = dict(owner=0, tag=0, payload=0, payload_owner=0, cases=dict(start=0, count=0), public_match=False, at=0)
CASE = dict(value=0, negative=False, member=0, name=NONE, at=0)


def require(test, message):
    if not test:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'tagged-constructors'
            and data.get('range') == 'C2200-C2299', 'wrong constructor fixture scope')
    cases, probes = data['cases'], data['probes']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(2200, 2240)]
            and len({c['name'] for c in cases}) == 40, 'incomplete constructor matrix')
    require([c['id'] for c in probes] == ['seventieth-constructor'], 'missing wide canonical constructor')
    for c in cases+probes:
        require(type(c['host']) is bool and type(c['seed_exit']) is int and c['seed_exit'] in (0, 1, 2), 'invalid constructor transport/reference oracle')
        for phase in ('moves', 'checked'):
            require(set(c['expected'][phase]) == {'phase', 'code', 'at'}
                    and all(type(x) is int and x >= 0 for x in c['expected'][phase].values()), 'invalid constructor boundary')
        meta = c['expected']['metadata']
        require(meta is None or len(meta['tagged']) <= 2, 'metadata observer capacity exceeded')
    return cases, probes


def driver():
    return '''import compiler::resource_storage as r;import compiler::resource_moves as moves;
import compiler::resource_flow as flow;import compiler::resource_model as model;
import compiler::parser as parser;import compiler::source as text;
type Diagnostic = {phase:u8,code:u8,at:usize};
type Tag = {owner:usize,tag:usize,payload:usize,payload_owner:usize,cases:parser::Range,public_match:bool,at:usize};
type Data = {tagged:usize,cases:usize,t0:Tag,t1:Tag,c0:model::TagCase,c1:model::TagCase,c2:model::TagCase,c3:model::TagCase,last:model::TagCase};
type Meta = {data:Option<Data>,error:Diagnostic};
type Output = {host:bool,metadata:Option<Data>,prepared:Diagnostic,moves:Diagnostic,checked:Diagnostic};
fn zero()->Diagnostic{return Diagnostic{phase:0,code:0,at:0};}
fn source(bytes:&Vec<u8>)->Option<text::Source>{let mut b=vec_new::<u8>();let mut i=1usize;
 while i<vec_len(bytes){match vec_try_push(&mut b,vec_get_copy(bytes,i)){None=>{},Some(_)=>{return None;},};i=i+1;}
 match text::from_bytes(b){Ok(s)=>{return Some(s);},Err(_)=>{return None;},};}
fn q_t(p:&r::Prepared,i:usize)->Tag{if i>=r::tagged_count(p){return Tag{owner:0,tag:0,payload:0,payload_owner:0,cases:parser::Range{start:0,count:0},public_match:false,at:0};}
 let t=r::tagged(p,i);return Tag{owner:r::type_info(p,t.type_id).declaration,tag:t.tag,payload:t.payload,payload_owner:r::type_info(p,t.payload_type).declaration,cases:t.cases,public_match:t.public_match,at:t.at};}
fn q_c(p:&r::Prepared,i:usize)->model::TagCase{if i<r::tag_case_count(p){return r::tag_case(p,i);}return model::TagCase{value:0,negative:false,member:0,name:None,at:0};}
fn collect(p:&r::Prepared)->Data{let mut last=0usize;if r::tag_case_count(p)!=0{last=r::tag_case_count(p)-1;}
 return Data{tagged:r::tagged_count(p),cases:r::tag_case_count(p),t0:q_t(p,0),t1:q_t(p,1),c0:q_c(p,0),c1:q_c(p,1),c2:q_c(p,2),c3:q_c(p,3),last:q_c(p,last)};}
fn metadata(bytes:&Vec<u8>)->Meta{match source(bytes){None=>{return Meta{data:None,error:Diagnostic{phase:255,code:254,at:0}};},Some(s)=>{
 match r::analyze(s,64){Err(e)=>{return Meta{data:None,error:Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset}};},Ok(p)=>{
 if r::tagged_count(&p)>2{return Meta{data:None,error:Diagnostic{phase:255,code:253,at:0}};}
 return Meta{data:Some(collect(&p)),error:zero()};},};},};}
fn moved(bytes:&Vec<u8>)->Diagnostic{match source(bytes){None=>{return Diagnostic{phase:255,code:254,at:0};},Some(s)=>{
 match moves::analyze(s,64){Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return zero();},};},};}
fn checked(bytes:&Vec<u8>,host:bool)->Diagnostic{let mut grants=vec_new::<flow::Grant>();if host{
 match vec_try_push(&mut grants,flow::Grant{function:0,operation:1}){None=>{},Some(_)=>{return Diagnostic{phase:255,code:7,at:0};},};
 match vec_try_push(&mut grants,flow::Grant{function:1,operation:2}){None=>{},Some(_)=>{return Diagnostic{phase:255,code:7,at:0};},};}
 match source(bytes){None=>{return Diagnostic{phase:255,code:254,at:0};},Some(s)=>{match flow::analyze(s,64,&grants){
 Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return zero();},};},};}
fn failure(code:u8)->Output{let e=Diagnostic{phase:255,code:code,at:0};return Output{host:false,metadata:None,prepared:e,moves:e,checked:e};}
fn main()->Output{let mut b=vec_new::<u8>();let status=io_read_input(&mut b);if status!=0{return failure(status);}
 if vec_len(&b)==0{return failure(252);}let flag=vec_get_copy(&b,0);if flag>1{return failure(252);}
 let host=flag==1;let meta=metadata(&b);return Output{host:host,metadata:meta.data,prepared:meta.error,moves:moved(&b),checked:checked(&b,host)};}
'''


def expected(case):
    e = case['expected']; out = dict(host=case['host'], metadata=NONE, prepared=copy.deepcopy(ZERO), moves=e['moves'], checked=e['checked'])
    if e['metadata'] is None:
        out['prepared'] = copy.deepcopy(e['moves']); return out
    m = e['metadata']; data = dict(tagged=len(m['tagged']), cases=len(m['cases']))
    for i in range(2): data[f't{i}'] = copy.deepcopy(m['tagged'][i] if i < len(m['tagged']) else TAG)
    for i in range(4): data[f'c{i}'] = copy.deepcopy(m['cases'][i] if i < len(m['cases']) else CASE)
    data['last'] = copy.deepcopy(m['cases'][-1] if m['cases'] else CASE)
    out['metadata'] = {'Some': data}; return out


def check(case, raw):
    value = protocol.decode(raw)
    protocol.require_equal(case, value, protocol.returned(expected(case)), 'tagged_constructor_mismatch')
    return value['value']


def negative_controls(case, value):
    count = 0
    for path, old in storage.scalar_paths(value):
        bad = copy.deepcopy(value); cursor = bad
        for k in path[:-1]: cursor = cursor[k]
        cursor[path[-1]] = not old if type(old) is bool else old+1
        try: check(case, json.dumps(protocol.returned(bad)))
        except ValueError: count += 1
        else: raise ValueError('constructor observation mutation accepted: '+repr(path))
    return count


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', constructors_verified=False, protected_writes_closed=False,
                  member_refinements_verified=False, public_match_semantics_verified=False,
                  cleanup_verified=False, user_codegen_verified=False, cases=[], probes=[], mutations=0, protocol_controls=[], reference_decisions=[], owner_controls=[])
    result['manifest_sha256'] = digest(FIXTURES)
    root = recorder.directory/'tagged-constructors'; root.mkdir(); isolated = root/'standalone'; isolated.mkdir()
    def project(name, source):
        folder = root / (name + "-source"); folder.mkdir(); (folder/'main.cappu').write_text(source, encoding='utf8', newline='\n'); manifest = folder/'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n', encoding='utf8'); return manifest
    manifest = project('consumer', driver()); target = root/('consumer.exe' if os.name == 'nt' else 'consumer')
    recorder.run([compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD]); native = isolated/target.name; shutil.copy2(target, native)
    result['emitter'] = dict(c_sha256=digest(target.with_suffix('.c')), binary_sha256=digest(native))
    cases, probes = fixtures()
    for case in cases+probes:
        folder = root/case['id']; folder.mkdir(); source = folder/'source.cappu'; source.write_bytes(case['source'].encode())
        packed = folder/'input.bin'; packed.write_bytes(bytes([int(case['host'])])+source.read_bytes()); outputs = []
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [native]
            out = recorder.run([*command, '--input', packed, '--fuel', '100000000'], cwd=isolated,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            value = check(case, out); outputs.append(protocol.decode(out)); (folder/(mode+'.json')).write_text(out, encoding='utf8')
            if mode == 'native':
                result['mutations'] += negative_controls(case, value)
                for replacement in (False, 0.0):
                    bad = protocol.decode(out); bad['choices_used'] = replacement
                    try: check(case, json.dumps(bad))
                    except ValueError: result['protocol_controls'].append(case['id']+'-'+repr(replacement))
                    else: raise ValueError('invalid constructor protocol accepted')
        require(protocol.exact(outputs[0], outputs[1]), 'VM/native finite constructor observations differ')
        recorder.run([compiler, 'check', source], expected=case['seed_exit'], kind='reference_decision_mismatch')
        result['probes' if case in probes else 'cases'].append(dict(id=case['id'], status='passed', source_sha256=digest(source), input_sha256=digest(packed), output_sha256=digest(folder/'native.json'), scope=case['scope']))
        result['reference_decisions'].append(dict(id=case['id'], exit=case['seed_exit'], scope=case['scope']))
    for name, body, code in (
        ('canonical-record-not-owner', 'fn bad(t:m::Tagged)->m::Types{return t;}', 'E2001'),
        ('prepared-storage-private', 'fn bad(p:&r::Prepared){let _=p.body;}', 'E1012')):
        control = project(name, 'import compiler::resource_model as m;import compiler::resource_storage as r;'+body+'fn main(){}'); forbidden = control.parent/'forbidden.exe'
        for command in ([compiler, 'check', control], [compiler, 'build', control, '-o', forbidden, '--cc', cc, *QUERY_BUILD]):
            out = recorder.run(command, expected=1)
            require('error['+code+']' in out and not forbidden.exists() and not forbidden.with_suffix('.c').exists(), 'constructor metadata forged an owner')
        result['owner_controls'].append(name)
    result.update(status='passed', constructors_verified=True, protected_writes_closed=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True); parser.add_argument('--cc')
    parser.add_argument('--output', type=Path); parser.add_argument('--timeout', type=float, default=600); args = parser.parse_args(argv)
    if args.timeout <= 0: parser.error('--timeout must be positive')
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file(): raise verify.Failure('tool_missing', 'Stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), tagged_constructors={}); accept(ctx.recorder, compiler, ctx.cc, ctx.report['tagged_constructors'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None: os.environ['CC'] = args.cc
        folder = (args.output or ROOT/'build/tagged-constructors'/uuid.uuid4().hex).resolve()
        report = verify.run_gates(folder, args.timeout, gates=(verify.Gate('tagged-constructors', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None: os.environ.pop('CC', None)
        else: os.environ['CC'] = previous
    print('Finite constructors', report['status'], '(not branch refinement, cleanup or user generation)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

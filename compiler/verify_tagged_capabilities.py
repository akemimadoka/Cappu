"""Verify source-bound tag edges and their capability-ledger consumer."""
import argparse
import copy
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler import verify_resource_storage as storage
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD

FIXTURES = ROOT/'compiler/fixtures/variants/tagged-capabilities.json'
EMPTY = dict(seen=False, yes=False, no=False, guarded=False, count=0,
             yes_count=0, no_count=0, yes_first=False, yes_last=False,
             no_first=False, no_last=False)


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data['component'] == 'tagged-capabilities'
            and data['range'] == 'C2400-C2499', 'invalid capability edge scope')
    cases, probes = data['cases'], data['probes']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(2400, 2434)]
            and len({c['name'] for c in cases}) == 34, 'missing capability edge cases')
    require([c['id'] for c in probes] == ['seventieth-resource-member'], 'missing wide resource member')
    for c in cases+probes:
        require(type(c['host']) is bool and type(c['bits']) is int and c['bits'] == 64
                and type(c['seed_exit']) is int and c['seed_exit'] in (0, 1, 2), 'invalid target/host/reference')
        require(len(c['proof_queries']) <= 1, 'one source-bound observation query supported')
        e = c['expected']
        require(set(e) == {'phase', 'code', 'at'} and all(type(x) is int and x >= 0 for x in e.values()), 'invalid exact diagnostic')
        for q in c['proof_queries']:
            require(type(q['at']) is int and 0 <= q['at'] < len(c['source'].encode()), 'invalid Source byte')
            require(set(q['expected']) == set(EMPTY) and all(type(q['expected'][k]) is type(v) for k, v in EMPTY.items()), 'invalid typed edge observation')
    return cases, probes


def driver():
    return '''import compiler::source as text;import compiler::resource_contracts as input;
import compiler::resource_flow as flow;
type Proof = {seen:bool,yes:bool,no:bool,guarded:bool,count:usize,yes_count:usize,no_count:usize,yes_first:bool,yes_last:bool,no_first:bool,no_last:bool};
type Output = {phase:u8,code:u8,at:usize,observation:Proof};
fn empty()->Proof{return Proof{seen:false,yes:false,no:false,guarded:false,count:0,yes_count:0,no_count:0,yes_first:false,yes_last:false,no_first:false,no_last:false};}
fn failure(phase:u8,code:u8,at:usize,observation:Proof)->Output{return Output{phase:phase,code:code,at:at,observation:observation};}
fn main()->Output{let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(255,status,0,empty());}
if vec_len(&raw)<5 || vec_get_copy(&raw,0)>1{return failure(255,252,0,empty());}
let host=vec_get_copy(&raw,0);let mut query=0usize;let mut factor=1usize;let mut i=1usize;
while i<5{query=query+(vec_get_copy(&raw,i) as usize)*factor;factor=factor*256;i=i+1;}
let mut bytes=vec_new::<u8>();while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return failure(255,7,0,empty());},};i=i+1;}
let mut grants=vec_new::<flow::Grant>();if host==1{
match vec_try_push(&mut grants,flow::Grant{function:0,operation:1}){None=>{},Some(_)=>{return failure(255,7,0,empty());},};
match vec_try_push(&mut grants,flow::Grant{function:1,operation:2}){None=>{},Some(_)=>{return failure(255,7,0,empty());},};}
match text::from_bytes(bytes){Err(_)=>{return failure(255,254,0,empty());},Ok(s)=>{
match input::analyze(s,64){Err(e)=>{return failure(e.phase,e.code,e.position.byte_offset,empty());},Ok(owner)=>{
let mut p=owner;let ready=input::cache_paths(&mut p);let mut observation=empty();i=0;
while ready&&i<input::value_count(&p){let n=input::node(&p,i);if n.kind==3&&n.start==query{
let edge=input::control_edge(&p,i);observation.seen=edge.seen;observation.yes=edge.yes;observation.no=edge.no;observation.guarded=edge.guarded;observation.count=edge.members.count;
let mut j=0usize;while j<edge.members.count{let yes=input::control_member(&p,i,true,j);let no=input::control_member(&p,i,false,j);
if yes{observation.yes_count=observation.yes_count+1;}if no{observation.no_count=observation.no_count+1;}
if j==0{observation.yes_first=yes;observation.no_first=no;}if j+1==edge.members.count{observation.yes_last=yes;observation.no_last=no;}j=j+1;}}
i=i+1;}
match flow::check(p,&grants){Err(e)=>{return failure(e.phase,e.code,e.position.byte_offset,observation);},Ok(_)=>{return failure(0,0,0,observation);},};
},};},};
}'''


def expected(case):
    observation = case['proof_queries'][0]['expected'] if case['proof_queries'] else EMPTY
    return dict(case['expected'], observation=copy.deepcopy(observation))


def check(case, raw):
    value = protocol.decode(raw)
    protocol.require_equal(case, value, protocol.returned(expected(case)), 'tagged_capability_edge_mismatch')
    return value['value']


def accept(recorder, compiler, cc, result):
    result.update(status='running', complete_language_acceptance=False, capability_tag_edges_verified=False,
                  original_identity_variant_routing_verified=False, cleanup_verified=False,
                  user_variant_codegen_verified=False, cases=[], probes=[], mutations=0,
                  protocol_controls=[], owner_controls=[], manifest_sha256=digest(FIXTURES))
    root = recorder.directory/'tagged-capabilities';root.mkdir();isolated=root/'standalone';isolated.mkdir()
    def project(name, source):
        folder= root / (name + "-source");folder.mkdir();(folder/'main.cappu').write_text(source, encoding='utf8', newline='\n')
        manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n', encoding='utf8');return manifest
    manifest=project('consumer',driver());target=root/('consumer.exe' if os.name=='nt' else 'consumer')
    recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]);native=isolated/target.name;shutil.copy2(target,native)
    result.update(c_sha256=digest(target.with_suffix('.c')),binary_sha256=digest(native))
    cases,probes=fixtures()
    for c in cases+probes:
        folder=root/c['id'];folder.mkdir();source=folder/'source.cappu';source.write_bytes(c['source'].encode())
        at=c['proof_queries'][0]['at'] if c['proof_queries'] else 0xffffffff
        packed=folder/'input.bin';packed.write_bytes(bytes([int(c['host'])])+struct.pack('<I',at)+source.read_bytes())
        for mode in ('vm','native'):
            command=[compiler,'run',manifest] if mode=='vm' else [native]
            raw=recorder.run([*command,'--input',packed,'--fuel','100000000'],cwd=isolated,env={**os.environ,'PATH':''} if mode=='native' else None)
            value=check(c,raw);(folder/(mode+'.json')).write_text(raw,encoding='utf8')
            if mode=='native':
                for path,old in storage.scalar_paths(value):
                    bad=copy.deepcopy(value);cursor=bad
                    for key in path[:-1]:cursor=cursor[key]
                    cursor[path[-1]]=not old if type(old) is bool else old+1
                    try:check(c,json.dumps(protocol.returned(bad)))
                    except ValueError:result['mutations']+=1
                    else:raise ValueError('capability evidence mutation accepted: '+repr(path))
                for replacement in (False,0.0):
                    bad=protocol.decode(raw);bad['choices_used']=replacement
                    try:check(c,json.dumps(bad))
                    except ValueError:result['protocol_controls'].append(c['id']+'-'+repr(replacement))
                    else:raise ValueError('untyped protocol field accepted')
        reference=recorder.run([compiler,'check',source],expected=c['seed_exit'])
        require(re.findall(r'error\[(E\d+)\]',reference)==c['seed_diagnostics'], 'reference diagnostic changed')
        result['probes' if c in probes else 'cases'].append(dict(id=c['id'],status='passed',source_sha256=digest(source),input_sha256=digest(packed),native_sha256=digest(folder/'native.json'),scope=c['scope'],seed_exit=c['seed_exit']))
    for name,source,code in (
        ('private-observation-cache','import compiler::resource_contracts as c;fn bad(p:&c::Contracts){let _=p.paths;}fn main(){}','E1012'),
        ('foreign-data-not-contracts','import compiler::resource_contracts as c;import compiler::resource_path_state as s;fn bad(p:s::Data)->c::Contracts{return p;}fn main(){}','E2001'),
    ):
        m=project(name,source);target=m.parent/'forbidden.exe'
        for command in ([compiler,'check',m],[compiler,'build',m,'-o',target,'--cc',cc, *QUERY_BUILD]):
            raw=recorder.run(command,expected=1);require('error['+code+']' in raw and not target.exists() and not target.with_suffix('.c').exists(),'foreign observation owner accepted')
        result['owner_controls'].append(name)
    result.update(status='passed',capability_tag_edges_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',required=True,type=Path);p.add_argument('--cc');p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),tagged_capabilities={});accept(ctx.recorder,tool,ctx.cc,ctx.report['tagged_capabilities'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        folder=(args.output or ROOT/'build/tagged-capabilities'/uuid.uuid4().hex).resolve()
        report=verify.run_gates(folder,args.timeout,gates=(verify.Gate('tagged-capabilities',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Tagged capabilities',report['status'],'(static component, not user cleanup/codegen)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())

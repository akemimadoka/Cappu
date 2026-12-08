"""Check real match origins/capabilities, with cleanup-plan execution still closed."""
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
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position

FIXTURES = ROOT / 'compiler/fixtures/variants/named-match-capabilities.json'


def require(value, message):
    if not value:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'named-match-capabilities'
            and data.get('scope') == 'origin-capability-obligations-not-cleanup-execution', 'wrong capability manifest')
    rows = data['cases']
    require([c['id'] for c in rows] == [f'C{i}' for i in range(3200, 3234)], 'missing match capability case')
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'changed frozen capability Source')
        require(len(c['grants']) <= 16 and all(type(f) is int and 0 <= f < 256 and type(op) is int and 0 <= op < 256
                for f, op in c['grants']), 'bad explicit observer grant')
    return rows


def driver():
    prefix = storage.driver().split('fn root(')[0].replace('resource_storage as r', 'resource_flow as r')
    return prefix + r'''
import compiler::resource_plan as plan;
fn boolean(w:&mut Writer,v:bool){if v{put(w,116);put(w,114);put(w,117);put(w,101);}else{put(w,102);put(w,97);put(w,108);put(w,115);put(w,101);}}
fn failure(code:u8)->r::Diagnostic{return r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}};}
fn valid(p:&r::Checked)->bool{
    if r::root_count(p)!=r::member_root_count(p){return false;}let mut i=0usize;let mut snapshots=0usize;
    while i<r::root_count(p){let a=r::root_info(p,i);let b=r::member_root(p,i);if a.kind!=b.kind||a.index!=b.index||a.type_id!=b.type_id{return false;}
        if a.kind==5{snapshots=snapshots+1;}i=i+1;}
    if snapshots!=r::match_count(p){return false;}i=0;let mut cases=0usize;
    while i<r::match_count(p){let span=r::match_cases(p,i);if span.start!=cases{return false;}cases=cases+span.count;let mut j=0usize;
        while j<span.count{let c=r::match_case(p,span.start+j);let a=r::match_arm(p,c.arm);if c.owner!=i||a.owner!=i{return false;}
            match a.member{Some(place)=>{let depth=r::place_depth(p,place);if depth!=2{return false;}
                match r::place_step(p,place,depth-1){Some(field)=>{if field!=r::tag_case(p,c.case_id).member{return false;}},None=>{return false;}};},None=>{}};
            j=j+1;}i=i+1;}
    return cases==r::match_case_count(p);
}
fn serialize(p:r::Checked)->r::Diagnostic{
    if !valid(&p)||r::match_count(&p)==0{return failure(251);}let at=r::match_syntax(&p,0).keyword.start;
    let mut w=Writer{bytes:vec_new::<u8>(),failed:false};put(&mut w,91);number(&mut w,1);item(&mut w,r::match_count(&p));
    let mut rigid=0usize;let mut fresh=0usize;let mut i=0usize;
    while i<r::origin_count(&p){let o=r::origin(&p,i);if o.kind==1{rigid=rigid+1;}else if o.kind==2{fresh=fresh+1;}else{return failure(251);}i=i+1;}
    item(&mut w,rigid);item(&mut w,fresh);put(&mut w,44);put(&mut w,91);i=0;let mut count=0usize;
    while i<r::root_count(&p){let root=r::root_info(&p,i);if root.kind==4{
        let mut arm=r::match_arm_count(&p);let mut j=0usize;
        while j<r::match_arm_count(&p){let a=r::match_arm(&p,j);match a.binding{Some(place)=>{let b=r::place_info(&p,place);
            if b.kind==4&&b.root==root.index{if b.type_id!=root.type_id||arm!=r::match_arm_count(&p){return failure(251);}arm=j;}
        },None=>{}};j=j+1;}
        if arm==r::match_arm_count(&p){return failure(251);}comma(&mut w,count);put(&mut w,91);number(&mut w,r::match_arm_syntax(&p,arm).pattern.start);put(&mut w,44);put(&mut w,91);j=0;
        while j<root.slots.count{let s=r::slot(&p,root.slots.start+j);if s.root!=i{return failure(251);}comma(&mut w,j);put(&mut w,91);put(&mut w,91);let mut k=0usize;
            while k<s.path.count{comma(&mut w,k);number(&mut w,r::field(&p,r::path_at(&p,s.path.start+k)).name.start);k=k+1;}put(&mut w,93);put(&mut w,44);put(&mut w,91);
            let ty=r::type_info(&p,s.type_id);k=0;while k<ty.capabilities.count{comma(&mut w,k);number(&mut w,r::capability(&p,ty.capabilities.start+k));k=k+1;}put(&mut w,93);put(&mut w,93);j=j+1;
        }put(&mut w,93);put(&mut w,93);count=count+1;
    }i=i+1;}put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
    while i<r::call_count(&p){let c=r::call(&p,i);comma(&mut w,i);put(&mut w,91);number(&mut w,r::value(&p,c.node).origin);put(&mut w,44);boolean(&mut w,c.reachable);put(&mut w,93);i=i+1;}put(&mut w,93);put(&mut w,44);
    match plan::lower(p){Ok(_)=>{return failure(250);},Err(e)=>{
        if e.phase!=10||e.code!=10||e.position.byte_offset!=at{return failure(250);}
        put(&mut w,91);number(&mut w,e.phase as usize);item(&mut w,e.code as usize);item(&mut w,e.position.byte_offset);put(&mut w,93);
    }};
    put(&mut w,93);if w.failed{return failure(252);}let status=io_write_output(&w.bytes);if status!=0{return failure(status);}
    return r::Diagnostic{phase:0,code:0,position:text::Position{byte_offset:0,line:1,column:1}};
}
fn main()->r::Diagnostic{
    let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(status);}if vec_len(&raw)==0{return failure(253);}
    let count=vec_get_copy(&raw,0) as usize;if count>16||vec_len(&raw)<1+2*count{return failure(253);}
    let mut grants=vec_new::<r::Grant>();let mut i=0usize;
    while i<count{let f=vec_get_copy(&raw,1+2*i) as usize;let op=vec_get_copy(&raw,2+2*i);
        match vec_try_push(&mut grants,r::Grant{function:f,operation:op}){None=>{},Some(_)=>{return failure(7);}};i=i+1;}
    let mut bytes=vec_new::<u8>();i=1+2*count;
    while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return failure(7);}};i=i+1;}
    match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(s)=>{
        match r::analyze(s,64,&grants){Err(e)=>{return e;},Ok(p)=>{return serialize(p);}};
    }};
}
'''


def normalize(raw):
    require(type(raw) is list and len(raw) == 7 and type(raw[0]) is int and raw[0] == 1, 'wrong capability format')
    require(all(type(raw[i]) is int and raw[i] >= 0 for i in (1, 2, 3)), 'wrong capability counts')
    require(type(raw[4]) is list and type(raw[5]) is list and type(raw[6]) is list and len(raw[6]) == 3, 'wrong capability tables')
    for row in raw[4]:
        require(type(row) is list and len(row) == 2 and type(row[0]) is int and row[0] >= 0 and type(row[1]) is list, 'wrong payload row')
        for slot in row[1]:
            require(type(slot) is list and len(slot) == 2 and all(type(a) is list for a in slot)
                    and all(type(v) is int and v >= 0 for a in slot for v in a), 'wrong payload path or capabilities')
    for row in raw[5]:
        require(type(row) is list and len(row) == 2 and type(row[0]) is int and row[0] >= 0 and type(row[1]) is bool, 'wrong call identity/reachability')
    require(all(type(v) is int and v >= 0 for v in raw[6]), 'wrong plan boundary')
    require(len({r[0] for r in raw[4]}) == len(raw[4]) and len({r[0] for r in raw[5]}) == len(raw[5]), 'duplicate payload/call identity')
    return dict(matches=raw[1], origins=raw[2:4], bindings=sorted(raw[4]), calls=sorted(raw[5]), plan=raw[6])


def expected(c):
    e=copy.deepcopy(c['expected'])
    e['plan']=[10,10,c['source'].index('match ')]
    return e


def controls(c, raw):
    changes=[]
    for index,value in [(0,False),(1,0),(2,1),(3,0),(4,[]),(5,[]),(6,[0,0,0])]:
        bad=copy.deepcopy(raw);bad[index]=value;changes.append((f'wrong-field-{index}',bad))
    bad=copy.deepcopy(raw);bad[4][0][1][0][1]=[1];changes.append(('lost-A-capability',bad))
    bad=copy.deepcopy(raw);bad[4][0][1][0][1]=[0];changes.append(('lost-B-capability',bad))
    bad=copy.deepcopy(raw);bad[4][0][1][0][0]=[0];changes.append(('wrong-member-path',bad))
    bad=copy.deepcopy(raw);bad[4].append(copy.deepcopy(bad[4][0]));changes.append(('duplicate-binding',bad))
    bad=copy.deepcopy(raw);bad[5][0][1]=1;changes.append(('integer-reachability',bad))
    for name,bad in changes:
        try:require(protocol.exact(normalize(bad),expected(c)), 'corrupted match capability observation')
        except (ValueError,KeyError,IndexError,TypeError):continue
        raise ValueError('accepted corrupted capability observation '+name)
    return [name for name,_ in changes]


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete',match_capability_flow_verified=False,cleanup_execution_verified=False,
                  user_codegen_verified=False,cases=[],controls=[],manifest_sha256=digest(FIXTURES))
    root=recorder.directory/'named-match-capabilities';root.mkdir();project=root/'query';project.mkdir()
    isolated=root/'standalone';isolated.mkdir();(project/'main.cappu').write_text(driver(),encoding='utf-8',newline='\n')
    manifest=project/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
    binary=project/('query.exe' if os.name=='nt' else 'query');recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc])
    copied=isolated/binary.name;shutil.copy2(binary,copied)
    result.update(c_sha256=digest(binary.with_suffix('.c')),binary_sha256=digest(copied))
    for c in fixtures():
        folder=root/c['id'];folder.mkdir();source=folder/'source.cappu';source.write_bytes(c['source'].encode())
        payload=folder/'input.bin';payload.write_bytes(bytes([len(c['grants'])])+bytes(v for g in c['grants'] for v in g)+source.read_bytes())
        seen=[]
        for mode,cmd in [('vm',[compiler,'run',manifest]),('native',[copied])]:
            output=folder/(mode+'.json');text=recorder.run([*cmd,'--input',payload,'--output',output,'--fuel',str(c['fuel'])],cwd=isolated,
                env={**os.environ,'PATH':''} if mode=='native' else None)
            e=c['expected'].get('error',dict(phase=0,code=0,at=0));diagnostic=dict(phase=e['phase'],code=e['code'],position=position(source.read_bytes(),e['at']))
            require(protocol.exact(protocol.decode(text),protocol.returned(diagnostic)),c['id']+' wrong capability diagnostic: '+text)
            require(output.exists()==('error' not in c['expected']),c['id']+' wrong capability output presence')
            raw=None
            if output.exists():
                raw=protocol.decode(output.read_text(encoding='utf-8'));require(protocol.exact(normalize(raw),expected(c)),c['id']+' differs from frozen capability oracle')
                if c['id']=='C3200' and mode=='native':result['controls']=controls(c,raw)
            seen.append((protocol.decode(text),raw))
        require(protocol.exact(seen[0],seen[1]),c['id']+' VM/native capability decisions differ')
        result['cases'].append(dict(id=c['id'],source_sha256=digest(source),input_sha256=digest(payload),output_sha256=digest(folder/'native.json') if raw else None))
    from compiler import verify_match_evaluation_input
    result['evaluation_input']={}
    verify_match_evaluation_input.accept(recorder,compiler,cc,result['evaluation_input'])
    result.update(status='passed',match_capability_flow_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',type=Path,required=True);p.add_argument('--cc')
    p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=900);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure('tool_missing','Stage 0 missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),named_match_capabilities={})
        accept(ctx.recorder,tool,ctx.cc,ctx.report['named_match_capabilities'])
    previous=os.environ.get('CC')
    try:
        if args.cc:os.environ['CC']=args.cc
        report=verify.run_gates((args.output or ROOT/'build/named-match-capabilities'/uuid.uuid4().hex).resolve(),args.timeout,
            gates=(verify.Gate('named-match-capabilities',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Named match capabilities',report['status'],'(cleanup/user codegen pending)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':raise SystemExit(main())

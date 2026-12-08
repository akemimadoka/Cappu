"""Observe Checked match normalization, without creating executable match Actions."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_named_match_capabilities as capabilities
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST,digest

FIXTURES=ROOT/'compiler/fixtures/variants/match-evaluation-input.json'

def require(value,message):
    if not value:raise ValueError(message)

def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data['schema']) is int and data['schema']==1 and data['component']=='match-evaluation-input'
            and data['scope']=='checked-normalization-not-action-execution','wrong match input manifest')
    rows=data['cases'];require([c['id'] for c in rows]==[f'C{i}' for i in range(3300,3320)],'missing match input case')
    for c in rows:require(hashlib.sha256(c['source'].encode()).hexdigest()==c['source_sha256'],'changed frozen match input Source')
    return rows

def driver():
    original=capabilities.driver()
    prefix=original.split('fn serialize(')[0]
    source=prefix+r'''
import compiler::evaluation_input as e;
import compiler::evaluation_plan as common;
fn equal(a:Option<usize>,b:Option<usize>)->bool{match a{Some(x)=>{match b{Some(y)=>{return x==y;},None=>{return false;}};},None=>{match b{Some(_)=>{return false;},None=>{return true;}};}};}
fn reach(p:&r::Checked,b:Option<usize>)->bool{match b{Some(i)=>{return r::boundary(p,i).reachable;},None=>{return false;}};}
fn valid_input(p:&r::Checked,q:&e::Input)->bool{
    if e::source_place_count(q)!=r::place_count(p)||e::match_count(q)!=r::match_count(p)||e::match_arm_count(q)!=r::match_arm_count(p)
        ||e::match_case_count(q)!=r::match_case_count(p)||e::node_count(q)!=r::value_count(p)||e::block_count(q)!=r::scope_count(p){return false;}
    let mut i=0usize;let mut paths=0usize;
    while i<e::source_place_count(q){let a=e::source_place(q,i);let b=r::place_info(p,i);
        if a.kind!=b.kind||a.root!=b.root||!equal(a.parent,b.parent)||a.type_id!=b.type_id||a.path.count!=r::place_depth(p,i)||a.path.start!=paths{return false;}
        let mut j=0usize;while j<a.path.count{match r::place_step(p,i,j){Some(f)=>{if e::source_path(q,a.path.start+j)!=f{return false;}},None=>{return false;}};j=j+1;}
        paths=paths+a.path.count;i=i+1;}
    if paths!=e::source_path_count(q){return false;}i=0;let mut links=0usize;
    while i<e::match_count(q){let a=e::match_info(q,i);let b=r::match_info(p,i);let s=r::match_syntax(p,i);let cs=r::match_cases(p,i);
        if a.expression!=b.expression||a.operand!=b.operand||a.storage!=b.storage||a.tag!=b.tag||a.at!=s.keyword.start||!equal(a.transfer,b.transfer)||!equal(a.join,b.join)
            ||a.arms.start!=links||a.arms.count!=s.arms.count||a.cases.start!=cs.start||a.cases.count!=cs.count||a.reachable!=reach(p,b.transfer)||a.normal!=reach(p,b.join){return false;}
        let storage=e::source_place(q,a.storage);let tag=e::source_place(q,a.tag);let n=e::node(q,a.expression);
        if storage.kind!=5||storage.root!=i||tag.kind!=5||tag.root!=i||tag.path.count!=1||n.kind!=14||n.index!=i{return false;}
        let mut j=0usize;while j<a.arms.count{if e::match_link(q,a.arms.start+j)!=r::match_link(p,s.arms.start+j){return false;}j=j+1;}
        links=links+a.arms.count;i=i+1;}
    i=0;while i<e::match_arm_count(q){let a=e::match_arm(q,i);let b=r::match_arm(p,i);let s=r::match_arm_syntax(p,i);let block=e::block(q,a.scope);let source=r::scope_statements(p,b.scope);
        if a.owner!=b.owner||a.scope!=b.scope||!equal(a.member,b.member)||!equal(a.binding,b.binding)||!equal(a.entry,b.entry)||!equal(a.residual,b.residual)
            ||a.pattern!=s.pattern.start||a.arrow!=s.arrow.start||a.entry_reachable!=reach(p,b.entry)||a.residual_reachable!=reach(p,b.residual)||block.start!=source.start||block.count!=source.count{return false;}
        match a.entry{Some(k)=>{if e::anchor(q,k).kind!=11{return false;}},None=>{return false;}};
        match a.residual{Some(k)=>{if e::anchor(q,k).kind!=12{return false;}},None=>{return false;}};
        match a.binding{Some(k)=>{if e::source_place(q,k).kind!=4{return false;}},None=>{}};i=i+1;}
    i=0;while i<e::match_case_count(q){let a=e::match_case(q,i);let b=r::match_case(p,i);let t=r::tag_case(p,b.case_id);
        if a.owner!=b.owner||a.case_id!=b.case_id||a.arm!=b.arm||a.member!=t.member||a.value!=t.value||a.negative!=t.negative||a.reachable!=b.reachable||e::match_arm(q,a.arm).owner!=a.owner{return false;}i=i+1;}
    return true;
}
fn serialize(p:r::Checked)->r::Diagnostic{
    let mut normalized:Option<e::Input>=None;match e::from_checked(&p){Err(_)=>{return failure(249);},Ok(q)=>{normalized=Some(q);}};
    match normalized{None=>{return failure(249);},Some(q)=>{
        if !valid(&p)||!valid_input(&p,&q){return failure(251);}
        let mut w=Writer{bytes:vec_new::<u8>(),failed:false};put(&mut w,91);number(&mut w,1);put(&mut w,44);put(&mut w,91);let mut i=0usize;
        while i<e::match_count(&q){let m=e::match_info(&q,i);comma(&mut w,i);put(&mut w,91);number(&mut w,m.at);item(&mut w,r::value(&p,m.operand).origin);put(&mut w,44);boolean(&mut w,m.reachable);put(&mut w,44);boolean(&mut w,m.normal);put(&mut w,44);put(&mut w,91);
            let tag=e::source_place(&q,m.tag);let mut j=0usize;while j<tag.path.count{comma(&mut w,j);number(&mut w,r::field(&p,e::source_path(&q,tag.path.start+j)).name.start);j=j+1;}put(&mut w,93);put(&mut w,44);put(&mut w,91);j=0;
            while j<m.arms.count{comma(&mut w,j);number(&mut w,e::match_arm(&q,e::match_link(&q,m.arms.start+j)).pattern);j=j+1;}put(&mut w,93);put(&mut w,44);put(&mut w,91);j=0;
            while j<m.cases.count{let c=e::match_case(&q,m.cases.start+j);comma(&mut w,j);put(&mut w,91);number(&mut w,c.value);put(&mut w,44);boolean(&mut w,c.negative);item(&mut w,r::field(&p,c.member).name.start);item(&mut w,e::match_arm(&q,c.arm).pattern);put(&mut w,44);boolean(&mut w,c.reachable);put(&mut w,93);j=j+1;}
            put(&mut w,93);put(&mut w,93);i=i+1;}
        put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;
        while i<e::match_arm_count(&q){let a=e::match_arm(&q,i);comma(&mut w,i);put(&mut w,91);number(&mut w,a.pattern);item(&mut w,e::match_info(&q,a.owner).at);put(&mut w,44);let mut bound=false;
            match a.binding{Some(_)=>{bound=true;},None=>{}};boolean(&mut w,bound);put(&mut w,44);put(&mut w,91);
            match a.binding{None=>{},Some(k)=>{let t=r::type_info(&p,e::source_place(&q,k).type_id);let mut j=0usize;
                while j<t.capabilities.count{comma(&mut w,j);number(&mut w,r::capability(&p,t.capabilities.start+j));j=j+1;}}};
            put(&mut w,93);put(&mut w,44);boolean(&mut w,a.entry_reachable);put(&mut w,44);boolean(&mut w,a.residual_reachable);put(&mut w,93);i=i+1;}
        put(&mut w,93);put(&mut w,93);if w.failed{return failure(252);}
        let matched=e::match_count(&q)!=0;let mut at=0usize;if matched{at=e::match_info(&q,0).at;}
        // The legacy planner walks the physical anchor table, which is not
        // Source/control-flow order (notably for a match in a while body).
        let mut blocked=false;let mut blocked_at=0usize;i=0;
        while i<e::boundary_count(&q){let b=e::anchor(&q,i);if !blocked&&b.kind>=10{blocked=true;blocked_at=b.at;}i=i+1;}
        match common::build(&q){Ok(_)=>{if matched{return failure(250);}},Err(err)=>{if !matched||!blocked||err.code!=9||err.at!=blocked_at{return failure(250);}}};
        match plan::lower(p){Ok(_)=>{if matched{return failure(250);}},Err(err)=>{if !matched||err.phase!=10||err.code!=10||err.position.byte_offset!=at{return failure(250);}}};
        let status=io_write_output(&w.bytes);if status!=0{return failure(status);}
        return r::Diagnostic{phase:0,code:0,position:text::Position{byte_offset:0,line:1,column:1}};
    }};
}
'''+'fn main()'+original.split('fn main()',1)[1]
    ordinary=next(c for c in fixtures() if c['id']=='C3316')['source'].encode()
    load=''.join('match vec_try_push(&mut bytes,'+str(b)+'){None=>{},Some(_)=>{return false;}};' for b in ordinary)
    legacy='''import compiler::moves as old;
fn legacy()->bool{let mut bytes=vec_new::<u8>();'''+load+'''
    match text::from_bytes(bytes){Err(_)=>{return false;},Ok(s)=>{
        match old::analyze(s,64){Err(_)=>{return false;},Ok(p)=>{
            match e::from_moves(&p){Err(_)=>{return false;},Ok(q)=>{
                if e::source_place_count(&q)!=0||e::source_path_count(&q)!=0||e::match_count(&q)!=0||e::match_arm_count(&q)!=0||e::match_case_count(&q)!=0{return false;}
                match common::build(&q){Err(_)=>{return false;},Ok(plan)=>{return common::step_count(&plan)!=0;}};
            }};
        }};
    }};
}
'''
    return legacy+source.replace('fn main()->r::Diagnostic{','fn main()->r::Diagnostic{if !legacy(){return failure(248);}')

def normalize(raw):
    require(type(raw) is list and len(raw)==3 and type(raw[0]) is int and raw[0]==1,'wrong match input format')
    matches,arms=raw[1:];require(type(matches) is list and type(arms) is list,'wrong match input tables')
    for m in matches:
        require(type(m) is list and len(m)==7 and all(type(m[i]) is int and m[i]>=0 for i in (0,1))
                and all(type(m[i]) is bool for i in (2,3)) and all(type(m[i]) is list for i in (4,5,6)),'wrong normalized match')
        require(all(type(x) is int and x>=0 for xs in m[4:6] for x in xs),'wrong match path/arm link')
        for c in m[6]:require(type(c) is list and len(c)==5 and all(type(c[i]) is int and c[i]>=0 for i in (0,2,3))
                              and all(type(c[i]) is bool for i in (1,4)),'wrong normalized case')
    for a in arms:require(type(a) is list and len(a)==6 and all(type(a[i]) is int and a[i]>=0 for i in (0,1))
                          and all(type(a[i]) is bool for i in (2,4,5)) and type(a[3]) is list
                          and all(type(x) is int and x>=0 for x in a[3]),'wrong normalized arm')
    require(len({m[0] for m in matches})==len(matches) and len({a[0] for a in arms})==len(arms),'duplicate normalized identity')
    return dict(matches=matches,arms=sorted(arms))

def controls(c,raw):
    variants=[]
    for label,path,value in [('format',[0],False),('match-reach',[1,0,2],1),('match-normal',[1,0,3],False),('tag',[1,0,4],[0]),
                             ('links',[1,0,5],[]),('cases',[1,0,6],[]),('member',[1,0,6,0,2],0),('negative',[1,0,6,0,1],0),
                             ('case-reach',[1,0,6,1,4],False),('bound',[2,0,2],1),('capabilities',[2,0,3],[1]),('residual',[2,0,5],False)]:
        changed=copy.deepcopy(raw);target=changed
        for index in path[:-1]:target=target[index]
        target[path[-1]]=value;variants.append((label,changed))
    bad=copy.deepcopy(raw);bad[2].append(copy.deepcopy(bad[2][0]));variants.append(('duplicate-arm',bad))
    for label,bad in variants:
        try:require(protocol.exact(normalize(bad),c['expected']),'corrupt match input')
        except (ValueError,KeyError,IndexError,TypeError):continue
        raise ValueError('accepted corrupt match input '+label)
    return [label for label,_ in variants]

def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',normalized_match_input_verified=False,legacy_input_verified=False,match_actions_verified=False,user_codegen_verified=False,
                  cases=[],controls=[],owner_controls=[],manifest_sha256=digest(FIXTURES))
    root=recorder.directory/'match-evaluation-input';root.mkdir();project=root/'query';project.mkdir();isolated=root/'standalone';isolated.mkdir()
    (project/'main.cappu').write_text(driver(),encoding='utf-8',newline='\n');manifest=project/'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
    binary=project/('query.exe' if os.name=='nt' else 'query');recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc])
    copied=isolated/binary.name;shutil.copy2(binary,copied);result.update(c_sha256=digest(binary.with_suffix('.c')),binary_sha256=digest(copied))
    for c in fixtures():
        folder=root/c['id'];folder.mkdir();source=folder/'source.cappu';source.write_bytes(c['source'].encode());payload=folder/'input.bin'
        payload.write_bytes(bytes([len(c['grants'])])+bytes(v for g in c['grants'] for v in g)+source.read_bytes());seen=[]
        for mode,cmd in [('vm',[compiler,'run',manifest]),('native',[copied])]:
            output=folder/(mode+'.json');text=recorder.run([*cmd,'--input',payload,'--output',output,'--fuel',str(c['fuel'])],cwd=isolated,env={**os.environ,'PATH':''} if mode=='native' else None)
            require(protocol.exact(protocol.decode(text),protocol.returned(dict(phase=0,code=0,position=dict(byte_offset=0,line=1,column=1)))),c['id']+' query failed: '+text)
            raw=protocol.decode(output.read_text(encoding='utf-8'));require(protocol.exact(normalize(raw),c['expected']),c['id']+' differs from frozen match input oracle');seen.append(raw)
            if c['id']=='C3300' and mode=='native':result['controls']=controls(c,raw)
        require(protocol.exact(seen[0],seen[1]),c['id']+' VM/native match input differs')
        result['cases'].append(dict(id=c['id'],source_sha256=digest(source),input_sha256=digest(payload),output_sha256=digest(folder/'native.json')))
    for name,body,code in [
        ('private-input','fn bad(p:&e::Input){let _=p.matches;}','E1012'),
        ('wrong-producer','import compiler::resource_moves as m;fn bad(p:&m::Moves){let _=e::from_checked(p);}','E2001'),
        ('not-checked','import compiler::resource_flow as r;fn bad(p:e::Input)->r::Checked{return p;}','E2001'),
        ('not-resource-program','import compiler::resource_plan as r;fn bad(p:e::Input){let _=r::lower(p);}','E2001')]:
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text('import compiler::evaluation_input as e;'+body+'fn main(){}',encoding='utf-8')
        m=folder/'cappu.toml';m.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8');target=folder/'forbidden.exe'
        for cmd in ([compiler,'check',m],[compiler,'build',m,'-o',target,'--cc',cc]):
            text=recorder.run(cmd,expected=1);require('error['+code+']' in text and not target.exists() and not target.with_suffix('.c').exists(),'match input owner boundary failed')
        result['owner_controls'].append(name)
    result.update(status='passed',normalized_match_input_verified=True,legacy_input_verified=True)

def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',type=Path,required=True);p.add_argument('--cc');p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=900);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure('tool_missing','Stage 0 missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),match_evaluation_input={});accept(ctx.recorder,tool,ctx.cc,ctx.report['match_evaluation_input'])
    previous=os.environ.get('CC')
    try:
        if args.cc:os.environ['CC']=args.cc
        report=verify.run_gates((args.output or ROOT/'build/match-evaluation-input'/uuid.uuid4().hex).resolve(),args.timeout,gates=(verify.Gate('match-evaluation-input',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Match evaluation input',report['status'],'(Actions/user codegen pending)');return {'passed':0,'failed':1,'incomplete':2}[report['status']]

if __name__=='__main__':raise SystemExit(main())

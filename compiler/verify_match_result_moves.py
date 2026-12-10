"""Verify match result initialization, moves and normal successors; not capability flow/execution."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler import verify_match_result_storage as storage
from compiler import verify_match_result_types as types
from compiler.verify_lexer import COMPILER_MANIFEST,digest,position,QUERY_BUILD
FIXTURES=ROOT/'compiler/fixtures/variants/match-result-moves.json'


def require(value,message):
    if not value:
        raise ValueError(message)


def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema']==1 and data.get('component')=='match-result-moves'
            and data.get('scope')=='path-initialization-and-moves-not-capability-flow-or-execution','wrong result move fixture')
    rows=data['cases'];require([c['id'] for c in rows]==[f'C{i}' for i in range(4000,4040)],'wrong result move registry')
    originals={c['id']:c for c in storage.fixtures()}
    for c in rows:
        require(hashlib.sha256(c['source'].encode()).hexdigest()==c['source_sha256'],'frozen move Source changed')
        if 'reference_id' in c:
            require(c['source']==originals[c['reference_id']]['source'],'changed prior storage Source')
    return rows


def driver():
    prefix=storage.driver().split('fn eq(')[0].replace('resource_storage as r','resource_moves as r')
    return prefix+r'''
import compiler::resource_model as model;import compiler::resource_contracts as contracts;
fn flag(p:&r::Moves,b:usize,place:usize)->usize{match r::boundary_state(p,b,r::place_cell(p,place)){Some(v)=>{return v as usize;},None=>{return 255;}};}
fn root_at(p:&r::Moves,id:usize)->usize{let v=r::place_info(p,id);
if v.kind==1{return r::parameter(p,v.root).name.start;}if v.kind==2{return r::statement(p,r::local(p,v.root).statement).byte_offset;}
if v.kind==3{return r::value(p,v.root).origin;}if v.kind==4{let mut i=0usize;while i<r::match_arm_count(p){match r::match_arm(p,i).binding{Some(bound)=>{if bound==id{match r::match_arm_syntax(p,i).binding{Some(t)=>{return t.start;},None=>{return 0;}};}},None=>{}};i=i+1;}return 0;}
if v.kind==5{return r::match_syntax(p,v.root).keyword.start;}return 0;}
fn reach(p:&r::Moves,b:Option<usize>)->bool{match b{Some(i)=>{return r::boundary(p,i).reachable;},None=>{return false;}};}
fn status_at(w:&mut Writer,p:&r::Moves,b:Option<usize>,place:Option<usize>){match b{Some(i)=>{match place{Some(id)=>{number(w,flag(p,i,id));},None=>{null(w);}};},None=>{null(w);}};}
fn scope_exit(p:&r::Moves,scope:usize)->Option<usize>{let mut i=0usize;while i<r::boundary_count(p){let a=r::anchor(p,i);if a.kind==2&&a.scope==scope{return Some(i);}i=i+1;}return None;}
fn serialize(p:&r::Moves)->u8{let mut w=Writer{bytes:vec_new::<u8>(),failed:false};put(&mut w,91);number(&mut w,1);put(&mut w,44);put(&mut w,91);
let mut i=0usize;while i<r::match_count(p){comma(&mut w,i);let m=r::match_info(p,i);let res=r::match_result(p,i);
put(&mut w,91);number(&mut w,r::match_syntax(p,i).keyword.start);put(&mut w,44);truth(&mut w,reach(p,m.transfer));put(&mut w,44);truth(&mut w,reach(p,m.join));put(&mut w,44);status_at(&mut w,p,m.join,res.place);put(&mut w,93);i=i+1;}
put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;while i<r::match_arm_count(p){comma(&mut w,i);let arm=r::match_arm(p,i);let a=r::arm_result(p,i);let result=r::match_result(p,arm.owner);let exit=scope_exit(p,arm.scope);let mut exists=false;
match a.reserve{Some(id)=>{if r::anchor(p,id).kind!=14||r::anchor(p,id).scope!=arm.scope{return 251;}exists=true;},None=>{}};
put(&mut w,91);number(&mut w,r::match_arm_syntax(p,i).pattern.start);put(&mut w,44);truth(&mut w,exists);put(&mut w,44);truth(&mut w,reach(p,a.reserve));put(&mut w,44);truth(&mut w,reach(p,exit));
put(&mut w,44);status_at(&mut w,p,a.reserve,result.place);put(&mut w,44);status_at(&mut w,p,exit,result.place);put(&mut w,44);
match a.value{Some(value)=>{status_at(&mut w,p,a.reserve,r::value(p,value).place);},None=>{null(&mut w);}};put(&mut w,93);i=i+1;}
put(&mut w,93);put(&mut w,44);put(&mut w,91);i=0;let mut count=0usize;while i<r::boundary_count(p){let anchor=r::anchor(p,i);
if anchor.kind==2||anchor.kind==3||anchor.kind==14{comma(&mut w,count);put(&mut w,91);number(&mut w,anchor.kind as usize);item(&mut w,anchor.at);put(&mut w,44);truth(&mut w,r::boundary(p,i).reachable);put(&mut w,44);put(&mut w,91);
let mut j=0usize;let mut roots=0usize;while j<r::cell_count(p){let cell=r::cell(p,j);match cell.parent{Some(_)=>{},None=>{match r::boundary_state(p,i,j){Some(value)=>{
comma(&mut w,roots);put(&mut w,91);number(&mut w,r::place_info(p,cell.place).kind as usize);item(&mut w,root_at(p,cell.place));item(&mut w,value as usize);item(&mut w,r::presence_at(p,i,j) as usize);item(&mut w,j);put(&mut w,93);roots=roots+1;},None=>{}};}};j=j+1;}
put(&mut w,93);item(&mut w,i);put(&mut w,93);count=count+1;}i=i+1;}
put(&mut w,93);put(&mut w,93);if w.failed{return 252;}return io_write_output(&w.bytes);}
fn fail(phase:u8,code:u8,at:text::Position)->typed::Diagnostic{return typed::Diagnostic{phase:phase,code:code,position:at};}
fn main()->typed::Diagnostic{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return fail(255,status,text::Position{byte_offset:0,line:1,column:1});}
match text::from_bytes(bytes){Err(_)=>{return fail(255,254,text::Position{byte_offset:0,line:1,column:1});},Ok(s)=>{match model::analyze_results(s){Err(e)=>{return fail(e.phase,e.code,e.position);},Ok(model)=>{
match contracts::resolve(model,64){Err(e)=>{return fail(e.phase,e.code,e.position);},Ok(c)=>{match r::check(c){Err(e)=>{return fail(e.phase,e.code,e.position);},Ok(p)=>{
return fail(0,serialize(&p),text::Position{byte_offset:0,line:1,column:1});}};}};}};}};}
'''


def normalize(raw):
    require(type(raw) is list and len(raw)==4 and type(raw[0]) is int and raw[0]==1,'wrong result move format')
    natural=storage.natural;nullable=lambda x:x is None or (type(x) is int and 0<=x<=2)
    require(all(type(t) is list for t in raw[1:]),'wrong result move tables')
    matches=[];arms=[];points=[]
    for row in raw[1]:
        require(type(row) is list and len(row)==4 and natural(row[0]) and all(type(x) is bool for x in row[1:3]) and nullable(row[3]),'wrong result move row')
        matches.append(dict(at=row[0],transfer=row[1],join=row[2],result=row[3]))
    for row in raw[2]:
        require(type(row) is list and len(row)==7 and natural(row[0]) and all(type(x) is bool for x in row[1:4]) and all(nullable(x) for x in row[4:]),'wrong arm move row')
        require(row[1] or not row[2],'reachable absent reserve')
        arms.append(dict(zip(['at','reserve','reserve_reachable','exit','result_at_reserve','result_at_exit','tail_at_reserve'],row)))
    for row in raw[3]:
        require(type(row) is list and len(row)==5 and type(row[0]) is int and row[0] in {2,3,14} and natural(row[1]) and type(row[2]) is bool and type(row[3]) is list and natural(row[4]),'wrong boundary row')
        roots=[]
        for r in row[3]:
            require(type(r) is list and len(r)==5 and natural(r[0]) and 1<=r[0]<=5 and natural(r[1])
                    and all(type(v) is int and 0<=v<=2 for v in r[2:4]) and natural(r[4]),'wrong root snapshot')
            roots.append(dict(kind=r[0],at=r[1],state=r[2],presence=r[3],cell_id=r[4]))
        # A binary expression and its first token can have the same Source
        # origin. Real cell identities distinguish their temporary owners.
        require(len({r['cell_id'] for r in roots})==len(roots),'duplicate root snapshot')
        points.append(dict(kind=row[0],at=row[1],reachable=row[2],roots=roots,boundary_id=row[4]))
    for rows in (matches,arms):
        require(len({r['at'] for r in rows})==len(rows),'duplicate match/arm identity');rows.sort(key=lambda r:r['at'])
    # Then/else scopes may share their source statement's start. Preserve
    # both owners using their actual boundary identities.
    require(len({p['boundary_id'] for p in points})==len(points),'duplicate boundary identity')
    return dict(matches=matches,arms=arms,points=points)


def compare(c,raw):
    observed=normalize(raw);expected=c['expected']
    for key in ('matches','arms'):
        require(protocol.exact(observed[key],sorted(expected[key],key=lambda r:r['at'])),c['id']+' wrong '+key+' state oracle')
    for point in expected['points']:
        found=[p for p in observed['points'] if (p['kind'],p['at'])==(point['kind'],point['at'])]
        require(len(found)==1 and found[0]['reachable']==point.get('reachable',True),c['id']+' wrong boundary probe reachability')
        for root in point['roots']:
            actual=[{k:v for k,v in r.items() if k!='cell_id'} for r in found[0]['roots'] if (r['kind'],r['at'])==(root['kind'],root['at'])]
            require(protocol.exact(actual,[root]),c['id']+' wrong selected real root state')
    return observed


def controls(case,raw):
    changes=[]
    for label,col,value in [('match-at',0,0),('join',2,False),('initialized',3,0),('boolean-state',3,True)]:
        bad=copy.deepcopy(raw);bad[1][0][col]=value;changes.append((label,bad))
    for label,col,value in [('arm-at',0,0),('reserve',1,False),('reach',2,False),('result',4,0),('tail',6,0)]:
        bad=copy.deepcopy(raw);bad[2][0][col]=value;changes.append((label,bad))
    for table in (1,2):
        bad=copy.deepcopy(raw);bad[table].pop();changes.append(('missing-'+str(table),bad))
        bad=copy.deepcopy(raw);bad[table].append(copy.deepcopy(bad[table][0]));changes.append(('duplicate-'+str(table),bad))
    for label,bad in changes:
        try:compare(case,bad)
        except (ValueError,TypeError,KeyError,IndexError):continue
        raise ValueError('accepted corrupt result move output '+label)
    return [name for name,_ in changes]


def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',result_moves_verified=False,capability_flow_verified=False,user_execution_verified=False,cases=[],controls=[],guards=[])
    root=recorder.directory/'match-result-moves';root.mkdir();isolated=root/'standalone';isolated.mkdir()
    def build(name,code):
        project=root/name;project.mkdir();(project/'main.cappu').write_text(code,encoding='utf8',newline='\n');manifest=project/'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8',newline='\n')
        binary=project/(name+('.exe' if os.name=='nt' else ''));recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc,*QUERY_BUILD])
        target=isolated/binary.name;binary.replace(target);return manifest,target
    manifest,native=build('query',driver());result.update(binary_sha256=digest(native),fixture_sha256=digest(FIXTURES))
    for c in fixtures():
        folder=root/c['id'];folder.mkdir();source=folder/'source.cappu';source.write_bytes(c['source'].encode());e=c['expected'].get('error') or dict(phase=0,code=0,byte_offset=0)
        expected=dict(phase=e['phase'],code=e['code'],position=position(source.read_bytes(),e['byte_offset']));seen=[]
        for mode,cmd in [('vm',[compiler,'run',manifest]),('native',[native])]:
            target=folder/(mode+'.json');stdout=recorder.run([*cmd,'--input',source,'--output',target,'--fuel','100000000'],cwd=isolated,env={**os.environ,'PATH':''} if mode=='native' else None)
            require(protocol.exact(protocol.decode(stdout),protocol.returned(expected)),c['id']+' wrong result move diagnostic')
            require(target.exists()==(e['phase']==0),c['id']+' wrong output presence')
            if e['phase']!=0:seen.append(None);continue
            raw=protocol.decode(target.read_text(encoding='utf8'));compare(c,raw);seen.append(raw)
            if mode=='native' and c['id']=='C4000':result['controls'].extend(controls(c,raw))
        require(protocol.exact(seen[0],seen[1]),c['id']+' VM/native move snapshots differ');result['cases'].append(dict(id=c['id'],status='passed',source_sha256=digest(source)))
    guard_manifest,guard=build('guard',types.guard_driver())
    for c in fixtures():
        if 'error' in c['expected']:continue
        expected=types.guard_expected(c['source'].encode().index(b'match '))
        for mode,cmd in [('vm',[compiler,'run',guard_manifest]),('native',[guard])]:
            stdout=recorder.run([*cmd,'--input',root/c['id']/'source.cappu','--fuel','150000000'],cwd=isolated,env={**os.environ,'PATH':''} if mode=='native' else None)
            require(protocol.exact(protocol.decode(stdout),protocol.returned(expected)),c['id']+' final Checked owner guard differs')
        result['guards'].append(c['id'])
    result.update(status='passed',result_moves_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',type=Path,required=True);p.add_argument('--cc');p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure('tool_missing','Stage 0 missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),match_result_moves={});accept(ctx.recorder,tool,ctx.cc,ctx.report['match_result_moves'])
    previous=os.environ.get('CC')
    try:
        if args.cc:os.environ['CC']=args.cc
        report=verify.run_gates((args.output or ROOT/'build/match-result-moves'/uuid.uuid4().hex).resolve(),args.timeout,gates=(verify.Gate('match-result-moves',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Match result moves',report['status'],'(path states only)');return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':raise SystemExit(main())

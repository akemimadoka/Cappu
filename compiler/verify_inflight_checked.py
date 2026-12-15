"""Same-owner in-flight Cells, identity/capability checks and backend guards."""
import argparse
import hashlib
import json
import os
import struct
from pathlib import Path
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/variants/inflight-checked.json'
KEYS = ('value', 'slots', 'caps', 'pending', 'separate_source')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data['schema']) is int and data['schema'] == 1 and data['scope'] == 'checked-inflight-owner', 'wrong Checked scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(4750, 4768)], 'missing Checked cases')
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
        require(type(c['function']) is int and c['source'].encode()[c['function']:c['function']+1] == b'f', 'bad function focus')
        require(set(c['focus']) == {'kind','at'} and all(type(x) is int for x in c['focus'].values())
                and c['focus']['kind'] in (1,3,5) and 0 <= c['focus']['at'] < len(c['source'].encode()), 'bad boundary focus')
        require(all(type(c[k]) is int and c[k] >= 0 for k in ('rigid','fresh')), 'bad origin count')
        require(len(c['rows']) <= 6 and type(c['reachable']) is bool, 'bad row count or reachability')
        for row in c['rows']:
            require(set(row) == set(KEYS) and type(row['separate_source']) is bool and all(type(row[k]) is int and row[k] >= 0 for k in KEYS[:-1]), 'bad checked row')
        for d in (c['plan'], c['error']):
            require(d is None or (set(d) == {'phase','code','at'} and all(type(x) is int and x >= 0 for x in d.values())), 'invalid diagnostic')
        for g in c['grants']:
            require(set(g) == {'function','operation'} and type(g['function']) is int and g['function'] >= 0 and type(g['operation']) is int and 1 <= g['operation'] <= 4, 'invalid grant')
        require(len({g['function'] for g in c['grants']}) == len(c['grants']), 'duplicate grant')
    return cases


def blank():
    return dict(value=0, slots=0, caps=0, pending=0, separate_source=False)


def expected(c):
    e = c['error'] or dict(phase=0, code=0, at=0)
    ok = c['error'] is None
    plan = c['plan'] if ok else dict(phase=0, code=0, at=0)
    out = dict(**e, mode=ok, aligned=ok, count=len(c['rows']), rigid=c['rigid'] if ok else 0,
               fresh=c['fresh'] if ok else 0, reachable=c['reachable'] if ok else False,
               input_code=0, input_at=0, input_matches=ok, input_pending=sum(r['pending'] != 0 for r in c['rows']) if ok and c['reachable'] and c['focus']['kind']==3 else 0, plan_phase=plan['phase'], plan_code=plan['code'], plan_at=plan['at'])
    out.update({f'r{i}': c['rows'][i] if i < len(c['rows']) else blank() for i in range(6)})
    return out


def check(c, raw):
    actual = protocol.decode(raw)
    require(protocol.exact(actual, protocol.returned(expected(c))), c['id']+' Checked in-flight differs: '+str(actual))
    return actual['value']


def driver():
    fields = ','.join(f'r{i}:Row' for i in range(6))
    init = ','.join(f'r{i}:blank()' for i in range(6))
    fills = ''.join(f'if count=={i}{{o.r{i}=row(&p,i,b);}}' for i in range(6))
    return '''import compiler::source as text;import compiler::resource_model as model;import compiler::resource_contracts as contracts;
import compiler::resource_flow as r;import compiler::evaluation_input as evaluation;import compiler::resource_plan as plan;import std::result as result;
type Row = {value:usize,slots:usize,caps:usize,pending:u8,separate_source:bool};
type Out = {phase:u8,code:u8,at:usize,mode:bool,aligned:bool,count:usize,rigid:usize,fresh:usize,reachable:bool,input_code:u8,input_at:usize,input_matches:bool,input_pending:usize,plan_phase:u8,plan_code:u8,plan_at:usize,'''+fields+'''};
fn blank()->Row{return Row{value:0,slots:0,caps:0,pending:0,separate_source:false};}
fn empty(phase:u8,code:u8,at:usize)->Out{return Out{phase:phase,code:code,at:at,mode:false,aligned:false,count:0,rigid:0,fresh:0,reachable:false,input_code:0,input_at:0,input_matches:false,input_pending:0,plan_phase:0,plan_code:0,plan_at:0,'''+init+'''};}
fn checked(s:text::Source,g:&Vec<r::Grant>,factory:u8)->result::Result<r::Checked,r::Diagnostic>{
if factory==1{return r::analyze_inflight(s,64,g);}
match model::analyze_results(s){Err(e)=>{return result::err::<r::Checked,r::Diagnostic>(r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},Ok(m)=>{
match contracts::resolve(m,64){Err(e)=>{return result::err::<r::Checked,r::Diagnostic>(r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},Ok(c)=>{let mut p=c;let _=contracts::cache_paths(&mut p);return r::check_inflight(p,g);}};}};}
fn row(p:&r::Checked,i:usize,b:usize)->Row{let x=r::inflight(p,i);let root=r::root_info(p,r::inflight_root(p,i));let mut caps=0usize;let mut j=0usize;while j<root.slots.count{caps=caps+r::type_info(p,r::slot(p,root.slots.start+j).type_id).capabilities.count;j=j+1;}
let mut pending=255u8;match r::boundary_state(p,b,r::place_cell(p,x.place)){Some(flag)=>{pending=flag;},None=>{},};let mut different=false;match r::value(p,x.value).place{Some(source)=>{different=source!=x.place;},None=>{different=true;},};
return Row{value:r::value(p,x.value).origin,slots:root.slots.count,caps:caps,pending:pending,separate_source:different};}
fn aligned(p:&r::Checked)->bool{let mut i=0usize;while i<r::inflight_count(p){let x=r::inflight(p,i);let place=r::place_info(p,x.place);let cell=r::cell(p,r::place_cell(p,x.place));let root=r::root_info(p,r::inflight_root(p,i));let v=r::value(p,x.value);
if root.kind!=3||root.index!=x.value||root.type_id!=v.type_id||place.kind!=3||place.root!=x.value||place.type_id!=v.type_id||cell.type_id!=v.type_id||cell.place!=x.place{return false;}
match cell.parent{Some(_)=>{return false;},None=>{},};match r::inflight_for_value(p,x.value){Some(id)=>{if id!=i{return false;}},None=>{return false;},};i=i+1;}return true;}
fn same_field(a:Option<usize>,b:Option<usize>)->bool{match a{Some(x)=>{match b{Some(y)=>{return x==y;},None=>{return false;}};},None=>{match b{Some(_)=>{return false;},None=>{return true;}};}};}
fn normalized(p:&r::Checked,q:&evaluation::Input)->bool{
if evaluation::inflight_count(q)!=r::inflight_count(p)||evaluation::block_count(q)!=r::scope_count(p){return false;}
let mut i=0usize;while i<r::inflight_count(p){let a=r::inflight(p,i);let b=evaluation::inflight(q,i);if a.value!=b.value||a.consumer!=b.consumer||a.ordinal!=b.ordinal||a.place!=b.place||a.scope!=b.scope||!same_field(a.field,b.field){return false;}
let place=evaluation::source_place(q,b.place);if place.kind!=3||place.root!=a.value||place.type_id!=r::value(p,a.value).type_id{return false;}i=i+1;}
let mut expected=0usize;i=0;while i<r::boundary_count(p){if r::anchor(p,i).kind==3&&r::boundary(p,i).reachable&&r::inflight_count(p)!=0{expected=expected+1;}i=i+1;}
if expected!=evaluation::inflight_return_count(q){return false;}let mut previous=0usize;i=0;while i<expected{let t=evaluation::inflight_return(q,i);if i!=0&&t.boundary<=previous{return false;}previous=t.boundary;let a=r::anchor(p,t.boundary);if a.kind!=3||!r::boundary(p,t.boundary).reachable{return false;}
let mut count=0usize;let mut j=0usize;while j<r::inflight_count(p){let x=r::inflight(p,j);if r::value(p,x.value).function==a.function{match r::boundary_state(p,t.boundary,r::place_cell(p,x.place)){Some(flag)=>{if flag!=0{count=count+1;}},None=>{return false;},};}j=j+1;}if count!=t.live.count{return false;}
j=0;let mut last=0usize;while j<t.live.count{let live=evaluation::inflight_live(q,t.live.start+j);if j!=0&&live.record<=last{return false;}last=live.record;let x=r::inflight(p,live.record);if r::value(p,x.value).function!=a.function||live.flag==0{return false;}
match r::boundary_state(p,t.boundary,r::place_cell(p,x.place)){Some(flag)=>{if flag!=live.flag{return false;}},None=>{return false;},};j=j+1;}i=i+1;}return true;}
fn inspect(p:r::Checked,focus:usize,kind:u8,at:usize)->Out{let mut f=r::function_count(&p);let mut b=r::boundary_count(&p);let mut i=0usize;while i<r::function_count(&p){if r::signature(&p,i).name.start==focus{f=i;}i=i+1;}if f==r::function_count(&p){return empty(255,1,focus);}
i=0;while i<r::boundary_count(&p){let a=r::anchor(&p,i);if a.function==f&&a.kind==kind&&a.at==at{if b!=r::boundary_count(&p){return empty(255,2,at);}b=i;}i=i+1;}if b==r::boundary_count(&p){return empty(255,3,at);}
let mut o=empty(0,0,0);o.mode=r::inflight_mode(&p);o.aligned=aligned(&p);o.reachable=r::boundary(&p,b).reachable;let mut count=0usize;i=0;while i<r::inflight_count(&p){let x=r::inflight(&p,i);if r::value(&p,x.value).function==f{if count>=6{return empty(255,4,count);}'''+fills+'''count=count+1;}i=i+1;}o.count=count;
i=0;while i<r::origin_count(&p){let x=r::origin(&p,i);if x.function==f{if x.kind==1{o.rigid=o.rigid+1;}else{o.fresh=o.fresh+1;}}i=i+1;}
match evaluation::from_checked(&p){Err(e)=>{o.input_code=e.code;o.input_at=e.at;},Ok(q)=>{o.input_matches=normalized(&p,&q);let mut k=0usize;while k<evaluation::inflight_return_count(&q){let t=evaluation::inflight_return(&q,k);if t.boundary==b{o.input_pending=t.live.count;}k=k+1;}}};
match plan::lower(p){Err(e)=>{o.plan_phase=e.phase;o.plan_code=e.code;o.plan_at=e.position.byte_offset;},Ok(_)=>{},};return o;}
fn read32(b:&Vec<u8>,at:usize)->usize{return (vec_get_copy(b,at) as usize)+(vec_get_copy(b,at+1) as usize)*256+(vec_get_copy(b,at+2) as usize)*65536+(vec_get_copy(b,at+3) as usize)*16777216;}
fn main()->Out{let mut raw=vec_new::<u8>();if io_read_input(&mut raw)!=0||vec_len(&raw)<11{return empty(255,5,0);}let factory=vec_get_copy(&raw,0);let focus=read32(&raw,1);let kind=vec_get_copy(&raw,5);let at=read32(&raw,6);let n=vec_get_copy(&raw,10) as usize;let mut j=11usize;if vec_len(&raw)<j+5*n{return empty(255,6,0);}let mut g=vec_new::<r::Grant>();let mut i=0usize;while i<n{match vec_try_push(&mut g,r::Grant{function:read32(&raw,j),operation:vec_get_copy(&raw,j+4)}){Some(_)=>{return empty(255,7,0);},None=>{},};j=j+5;i=i+1;}
let mut bytes=vec_new::<u8>();while j<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,j)){Some(_)=>{return empty(255,7,0);},None=>{},};j=j+1;}
match text::from_bytes(bytes){Err(_)=>{return empty(255,8,0);},Ok(s)=>{match checked(s,&g,factory){Err(e)=>{return empty(e.phase,e.code,e.position.byte_offset);},Ok(p)=>{return inspect(p,focus,kind,at);}};}};}
'''


def manifest(root):
    path = root / 'cappu.toml'
    path.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\nstd='+json.dumps((ROOT/'stdlib/cappu.toml').as_posix())+'\n',encoding='utf-8')
    return path


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete',scope='checked-inflight-owner',checked_inflight_verified=False,user_execution_verified=False,cases=[],owner_controls=[])
    root=recorder.directory/'inflight-checked';root.mkdir()
    (root/'main.cappu').write_text(driver(),encoding='utf-8');project=manifest(root)
    exe=root/('query.exe' if os.name=='nt' else 'query')
    recorder.run([compiler,'build',project,'-o',exe,'--cc',cc,*QUERY_BUILD])
    isolated=root/'standalone';isolated.mkdir();native=isolated/exe.name;exe.replace(native)
    for c in fixtures():
        seen=[]
        for factory in (0,1):
            source=root/(c['id']+'-'+str(factory)+'.bin')
            source.write_bytes(struct.pack('<BIBIB',factory,c['function'],c['focus']['kind'],c['focus']['at'],len(c['grants']))+b''.join(struct.pack('<IB',g['function'],g['operation']) for g in c['grants'])+c['source'].encode())
            for mode,cmd in [('vm',[compiler,'run',project]),('native',[native])]:
                raw=recorder.run([*cmd,'--input',source,'--fuel','200000000'],cwd=isolated,env={**os.environ,'PATH':''} if mode=='native' else None)
                seen.append(check(c,raw))
        require(all(protocol.exact(seen[0],x) for x in seen[1:]),c['id']+' factories/VM/native differ')
        result['cases'].append(dict(id=c['id'],status='passed'))
    for name,body in [
        ('consumer','fn take(p:&r::Checked)->usize{return r::place_count(p);}fn bad(d:&paths::Data)->usize{return take(d);}'),
        ('checked-factory','fn bad(d:paths::Data){let g=vec_new::<r::Grant>();let x=r::check(d,&g);}'),
        ('moves-factory','fn bad(d:paths::Data){let x=moves::check(d);}'),
        ('planner-input','fn take(p:&r::Checked)->usize{return r::place_count(p);}fn bad(d:&evaluation::Input)->usize{return take(d);}')]:
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text('import compiler::resource_flow as r;import compiler::resource_moves as moves;import compiler::resource_path_state as paths;import compiler::evaluation_input as evaluation;'+body+'fn main(){}',encoding='utf-8')
        m=manifest(folder);target=folder/'forbidden.exe'
        for cmd in ([compiler,'check',m],[compiler,'build',m,'-o',target,'--cc',cc,*QUERY_BUILD]):
            raw=recorder.run(cmd,expected=1)
            require('error[E2001]' in raw and not target.exists() and not target.with_suffix('.c').exists(),'unbound Data reached owner/consumer')
        result['owner_controls'].append(name)
    result.update(status='passed',checked_inflight_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',type=Path,required=True);p.add_argument('--output',type=Path,required=True);args=p.parse_args(argv)
    def run(ctx):
        if not args.cappu.is_file():raise verify.Failure('tool_missing','Stage 0 missing',incomplete=True)
        ctx.report['inflight_checked']={};accept(ctx.recorder,args.cappu.resolve(),ctx.cc,ctx.report['inflight_checked'])
    report=verify.run_gates(args.output.resolve(),gates=(verify.Gate('inflight-checked',run,tools=('cc',)),),complete_acceptance=False)
    print('inflight-checked '+report['status']+' (no user execution claim)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':raise SystemExit(main())

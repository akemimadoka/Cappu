"""Check bounded input-leaf route groups without reordering original Route IDs."""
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
from compiler import verify_evaluation_plan as common
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST,digest, QUERY_BUILD

FIXTURES=ROOT/'compiler/fixtures/variants/leaf-routes.json'
CAP=128
NONE={'None':True}
ZERO_GROUP=dict(kind=0,function=0,range=NONE,consumed=0,conditional=False,destination=NONE)
ZERO_ROUTE=dict(function=0,input=0,output=0,at=0)


def fixtures():
    d=protocol.decode(FIXTURES.read_text(encoding='utf-8'));rows=d['cases']
    common.require(type(d.get('schema')) is int and d['schema']==1 and d.get('component')=='checked-leaf-route-index','wrong leaf routes manifest')
    common.require([c['id'] for c in rows]==[f'leaf-routes-{i:02}' for i in range(10)],'missing leaf route controls')
    for c in rows:
        common.require(hashlib.sha256(c['source'].encode()).hexdigest()==c['source_sha256'],'frozen route Source changed')
        common.require(len(c['leaves'])<=CAP and len(c['routes'])<=CAP and len(c['groups'])==len(c['leaves']),'route observer capacity exceeded')
        common.require(sorted(c['index'])==list(range(len(c['routes']))),'incomplete prior Route identity oracle')
    return rows


def references():
    return {c['id']:c for name in ('original-routes','conditional-inputs')
            for key in ('cases','probes') for c in protocol.decode((FIXTURES.parent/(name+'.json')).read_text(encoding='utf-8'))[key]}


def driver():
    fields=['error:Option<typed::Diagnostic>','leaves:usize','routes:usize','invalid_leaf:bool','invalid_slot:bool']
    values=['error:None','leaves:r::leaf_count(&p.checked)','routes:r::route_count(&p.checked)',
            'invalid_leaf:invalid_leaf(&p)','invalid_slot:invalid_slot(&p)']
    empty=['error:Some(e)','leaves:0','routes:0','invalid_leaf:false','invalid_slot:false']
    for prefix,ty,query,zero in [('g','Group','group','zero_group()'),('z','Option<usize>','route_id','None'),('r','c::Route','route','zero_route()')]:
        for i in range(CAP):
            fields.append(f'{prefix}{i}:{ty}');values.append(f'{prefix}{i}:{query}(&p,{i})');empty.append(f'{prefix}{i}:{zero}')
    return '''import compiler::resource_plan as plan;import compiler::resource_flow as r;
import compiler::resource_contracts as c;import compiler::parser as parser;
import compiler::typed as typed;import compiler::source as text;
type Group = {kind:u8,function:usize,range:Option<parser::Range>,consumed:usize,conditional:bool,destination:Option<usize>};
type Output = {'''+','.join(fields)+'''};
fn zero_group()->Group{return Group{kind:0,function:0,range:None,consumed:0,conditional:false,destination:None};}
fn zero_route()->c::Route{return c::Route{function:0,input:0,output:0,at:0};}
fn group(p:&plan::Program,i:usize)->Group{
 if i>=r::leaf_count(&p.checked){return zero_group();}let leaf=r::leaf(&p.checked,i);
 return Group{kind:leaf.kind,function:leaf.function,range:r::leaf_routes(&p.checked,i),consumed:leaf.consumed.count,
  conditional:r::conditional_input(&p.checked,i),destination:leaf.destination};
}
fn route_id(p:&plan::Program,i:usize)->Option<usize>{return r::leaf_route_id(&p.checked,i);}
fn route(p:&plan::Program,i:usize)->c::Route{if i<r::route_count(&p.checked){return r::route_info(&p.checked,i);}return zero_route();}
fn invalid_leaf(p:&plan::Program)->bool{
 match r::leaf_routes(&p.checked,r::leaf_count(&p.checked)){Some(_)=>{return false;},None=>{},};
 match r::leaf_routes(&p.checked,18446744073709551615usize){Some(_)=>{return false;},None=>{},};return true;
}
fn invalid_slot(p:&plan::Program)->bool{
 match r::leaf_route_id(&p.checked,r::route_count(&p.checked)){Some(_)=>{return false;},None=>{},};
 match r::leaf_route_id(&p.checked,18446744073709551615usize){Some(_)=>{return false;},None=>{},};return true;
}
fn failed(e:typed::Diagnostic)->Output{return Output{'''+','.join(empty)+'''};}
fn failure(code:u8)->Output{return failed(typed::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}});}
fn u32_at(raw:&Vec<u8>,at:usize)->usize{return (vec_get_copy(raw,at) as usize)+(vec_get_copy(raw,at+1) as usize)*256+(vec_get_copy(raw,at+2) as usize)*65536+(vec_get_copy(raw,at+3) as usize)*16777216;}
fn main()->Output{
 let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(status);}
 if vec_len(&raw)<321 || vec_get_copy(&raw,0)>64{return failure(253);}
 let mut grants=vec_new::<r::Grant>();let mut i=0usize;
 while i<(vec_get_copy(&raw,0) as usize){let g=r::Grant{function:u32_at(&raw,1+i*5),operation:vec_get_copy(&raw,5+i*5)};
  match vec_try_push(&mut grants,g){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 let mut bytes=vec_new::<u8>();i=321;
 while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(source)=>{match plan::analyze(source,64,&grants){
  Err(e)=>{return failed(e);},Ok(p)=>{if r::leaf_count(&p.checked)>128 || r::route_count(&p.checked)>128{return failure(251);}
   return Output{'''+','.join(values)+'''};
  },}}};
}'''


def expected(case):
    value=dict(error=NONE,leaves=len(case['leaves']),routes=len(case['routes']),invalid_leaf=True,invalid_slot=True)
    for i in range(CAP):
        g=copy.deepcopy(ZERO_GROUP)
        if i<len(case['leaves']):
            leaf=case['leaves'][i];group=case['groups'][i];dest=case['destinations'][i]
            g=dict(kind=leaf['kind'],function=leaf['function'],range=NONE if group is None else {'Some':group},
                   consumed=leaf['consumed'],conditional=leaf['conditional'],destination=NONE if dest is None else {'Some':dest})
        value[f'g{i}']=g
        value[f'z{i}']=NONE if i>=len(case['index']) else {'Some':case['index'][i]}
        value[f'r{i}']=ZERO_ROUTE if i>=len(case['routes']) else case['routes'][i]
    return protocol.returned(value)


def check(case,raw):
    common.require(protocol.exact(protocol.decode(raw),expected(case)),case['id']+': leaf group / Route identity / source anchor changed')


def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',grouped_route_index_verified=False,cleanup_verified=False,
                  user_resource_codegen_verified=False,compiler_sha256=digest(compiler),manifest_sha256=digest(FIXTURES),cases=[],controls=[],reference_decisions=[])
    root=recorder.directory/'leaf-routes';root.mkdir();project=root/'consumer';project.mkdir()
    (project/'main.cappu').write_text(driver(),encoding='utf-8',newline='\n')
    manifest=project/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
    binary=project/'query.exe';recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc, *QUERY_BUILD])
    standalone=root/'standalone';standalone.mkdir();copied=standalone/binary.name;shutil.copy2(binary,copied)
    result['consumer']=dict(binary_sha256=digest(copied),c_sha256=digest(binary.with_suffix('.c')))
    refs=references()
    for case in fixtures():
        folder=root/case['id'];folder.mkdir();path=folder/'input.bin';path.write_bytes(common.encode(case));seen=[]
        source=folder/'source.cappu';source.write_bytes(case['source'].encode())
        previous=refs.get(case['reference'])
        if previous is not None:common.require(previous['source']==case['source'],'reference Source changed')
        seed=0 if previous is None else previous['seed_exit']
        checked=recorder.run([compiler,'check',source],expected=seed,kind='decision_mismatch')
        if seed==2:common.require('error[E0002]' in checked,'unsupported reference became an ordinary rejection')
        result['reference_decisions'].append(dict(id=case['id'],exit=seed))
        for mode,command in [('vm',[compiler,'run',manifest]),('native',[copied])]:
            raw=recorder.run([*command,'--input',path,'--fuel',str(case['fuel'])],cwd=standalone,
                             env={**os.environ,'PATH':''} if mode=='native' else None)
            (folder/(mode+'.json')).write_text(raw,encoding='utf-8',newline='\n');check(case,raw);seen.append(protocol.decode(raw))
        common.require(protocol.exact(*seen),'VM/native leaf route groups differ')
        for name in ('invalid-leaf','invalid-index','lost-empty-group','wrong-global-id','wrong-Source','bool-count'):
            bad=copy.deepcopy(seen[1]);value=bad['value']
            if name=='invalid-leaf':value['invalid_leaf']=False
            elif name=='invalid-index':value['invalid_slot']=False
            elif name=='lost-empty-group':
                i=next(i for i,g in enumerate(case['groups']) if g is not None)
                value[f'g{i}']['range']=NONE
            elif name=='wrong-global-id':value['z0']={'Some':len(case['routes'])}
            elif name=='wrong-Source':value['r0']['at']=len(case['source'].encode())+1
            else:value['leaves']=False
            try:check(case,json.dumps(bad))
            except ValueError:result['controls'].append(case['id']+'-'+name)
            else:raise ValueError('accepted leaf routes mutation '+name)
        result['cases'].append(dict(id=case['id'],status='passed',source_sha256=case['source_sha256'],input_sha256=digest(path),output_sha256=digest(folder/'native.json')))
    result['owner_controls']=[]
    for name,imports,body,code in [
        ('contracts-not-checked','import compiler::resource_contracts as c;','fn bad(p:&c::Contracts){let _=consume(p);}','E2001'),
        ('moves-not-checked','import compiler::resource_moves as m;','fn bad(p:&m::Moves){let _=consume(p);}','E2001'),
        ('private-index','import compiler::resource_contracts as c;','fn bad(p:&c::Contracts){let _=p.data.route_ids;}','E1012'),
        ('route-records-not-checked','import compiler::resource_contracts as c;','fn bad(p:Vec<c::Route>)->r::Checked{return p;}','E2001')]:
        folder=root/name;folder.mkdir();m=folder/'cappu.toml';m.write_bytes(manifest.read_bytes());target=folder/'forbidden.exe'
        (folder/'main.cappu').write_text('import compiler::resource_flow as r;'+imports+'fn consume(p:&r::Checked)->usize{match r::leaf_routes(p,0){Some(x)=>{return x.count;},None=>{return 0;},};}'+body+'fn main(){}',encoding='utf-8')
        for command in ([compiler,'check',m],[compiler,'build',m,'-o',target,'--cc',cc, *QUERY_BUILD]):
            out=recorder.run(command,expected=1);common.require('error['+code+']' in out and not target.exists() and not target.with_suffix('.c').exists(),'route index forged checked owner')
        result['owner_controls'].append(name)
    result.update(status='passed',grouped_route_index_verified=True)


def main(argv=None):
    import verify
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--cappu',type=Path,required=True)
    parser.add_argument('--cc');parser.add_argument('--output',type=Path);parser.add_argument('--timeout',type=float,default=600)
    args=parser.parse_args(argv)
    if args.timeout<=0:parser.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report['leaf_routes']={};accept(ctx.recorder,compiler,ctx.cc,ctx.report['leaf_routes'])
    previous=os.environ.get('CC')
    try:
        if args.cc:os.environ['CC']=args.cc
        report=verify.run_gates((args.output or ROOT/'build/leaf-routes'/uuid.uuid4().hex).resolve(),args.timeout,
                               gates=(verify.Gate('leaf-routes',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Leaf routes',report['status'],'(same-owner index, not cleanup execution)',flush=True)
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':raise SystemExit(main())

"""Read target width from the checked owner; retain the current 64-bit boundary."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST,digest,position, QUERY_BUILD
from compiler.verify_query_batch import vm_queries


def require(value,message):
    if not value:raise ValueError(message)


def cases():
    source='fn main()->usize{return 7;}'
    large='// 目标\r\nfn main()->usize{return 18446744073709551615;}'
    return [dict(id=f'target-{bits}-{route}-{i}',bits=bits,route=route,source=text)
            for i,text in enumerate((source,large)) for bits in (64,32,16,0,128) for route in (0,1)]


def driver():
    return '''import compiler::resource_flow as r;import compiler::resource_plan as plan;
import compiler::typed as typed;import compiler::source as text;
type Output = {error:Option<typed::Diagnostic>,before:u8,checked:u8,planned:u8};
fn failed(e:typed::Diagnostic)->Output{return Output{error:Some(e),before:0,checked:0,planned:0};}
fn failure(code:u8)->Output{return failed(typed::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}});}
fn inspect(p:plan::Program,before:u8)->Output{return Output{error:None,before:before,checked:r::target_bits(&p.checked),planned:plan::target_bits(&p)};}
fn main()->Output{
 let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(status);}
 if vec_len(&raw)<2{return failure(253);}let bits=vec_get_copy(&raw,0);let route=vec_get_copy(&raw,1);
 let mut bytes=vec_new::<u8>();let mut i=2usize;
 while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 let grants=vec_new::<r::Grant>();
 match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(source)=>{
  if route==0{match r::analyze(source,bits,&grants){Err(e)=>{return failed(e);},Ok(p)=>{
   let before=r::target_bits(&p);match plan::lower(p){Err(e)=>{return failed(e);},Ok(q)=>{return inspect(q,before);},};
  },};}else{match plan::analyze(source,bits,&grants){Err(e)=>{return failed(e);},Ok(p)=>{return inspect(p,0);},};}
 }};
}'''


def expected(case):
    if case['bits']==64:
        return dict(error={'None':True},before=64 if case['route']==0 else 0,checked=64,planned=64)
    # The existing BodyTypes target guard rejects non-64-bit inputs before
    # creating any Checked owner. This query must preserve that diagnostic.
    return dict(error={'Some':dict(phase=5,code=9,position=position(case['source'].encode(),0))},before=0,checked=0,planned=0)


def check(case,raw):
    wanted=protocol.returned(expected(case))
    require(protocol.exact(protocol.decode(raw),wanted),'resource target metadata or boundary changed')


def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',target_metadata_verified=False,target_32_supported=False,
                  compiler_sha256=digest(compiler),cases=[],controls=[])
    root=recorder.directory/'resource-target';root.mkdir();project=root/'consumer';project.mkdir()
    (project/'main.cappu').write_text(driver(),encoding='utf-8',newline='\n')
    manifest=project/'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
    binary=project/'query.exe';recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc, *QUERY_BUILD])
    standalone=root/'standalone';standalone.mkdir();copied=standalone/binary.name;shutil.copy2(binary,copied)
    result['consumer']=dict(binary_sha256=digest(copied),c_sha256=digest(binary.with_suffix('.c')))
    prepared = []
    for case in cases():
        folder=root/case['id'];folder.mkdir();path=folder/'input.bin';path.write_bytes(bytes((case['bits'],case['route']))+case['source'].encode())
        prepared.append((case, folder, path))
    vm_outputs = vm_queries(recorder, compiler, manifest, standalone,
                            [['--input', path, '--fuel', '50000000'] for _, _, path in prepared])
    for (case, folder, path), vm_raw in zip(prepared, vm_outputs):
        outputs=[]
        for mode,command in [('vm',[compiler,'run',manifest]),('native',[copied])]:
            raw=vm_raw if mode=='vm' else recorder.run([*command,'--input',path,'--fuel','50000000'],cwd=standalone,
                                                       env={**os.environ,'PATH':''})
            (folder/(mode+'.json')).write_text(raw,encoding='utf-8',newline='\n');check(case,raw);outputs.append(protocol.decode(raw))
        require(protocol.exact(*outputs),'VM/native target query differs')
        bad=outputs[1];bad['value']['planned']=32 if case['bits']==64 else 64
        try:check(case,json.dumps(bad))
        except ValueError:result['controls'].append(case['id'])
        else:raise ValueError('accepted forged target metadata')
        result['cases'].append(dict(id=case['id'],status='passed',input_sha256=digest(path),output_sha256=digest(folder/'native.json')))
    result.update(status='passed',target_metadata_verified=True)


def main(argv=None):
    import verify
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--cappu',type=Path,required=True)
    parser.add_argument('--cc');parser.add_argument('--output',type=Path);parser.add_argument('--timeout',type=float,default=600)
    args=parser.parse_args(argv)
    if args.timeout<=0:parser.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report['resource_target']={};accept(ctx.recorder,compiler,ctx.cc,ctx.report['resource_target'])
    previous=os.environ.get('CC')
    try:
        if args.cc:os.environ['CC']=args.cc
        report=verify.run_gates((args.output or ROOT/'build/resource-target'/uuid.uuid4().hex).resolve(),args.timeout,
                               gates=(verify.Gate('resource-target',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Resource target',report['status'],'(metadata, 64-bit only)',flush=True)
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':raise SystemExit(main())

"""Check symbolic Copy/drop requirements through a read-only Cappu owner."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

FIXTURES = Path(__file__).parent / 'fixtures/generics/properties.json'


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('type_properties_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('scope') == 'f0-type-properties', 'wrong type property scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'TP-{i:02d}' for i in range(1, 37)], 'missing property cases')
    return cases


def driver():
    return """import compiler::type_properties as prop;import compiler::source as text;
type Req={parameter:usize,copyable:bool};
type View={possible:bool,holds:bool,count:usize,overflow:bool,a:Req,b:Req,c:Req,d:Req};
type Output={found:bool,failed:Option<prop::Diagnostic>,copyable:View,discardable:View};
fn blank()->View{let r=Req{parameter:0,copyable:false};return View{possible:false,holds:false,count:0,overflow:false,a:r,b:r,c:r,d:r};}
fn view(p:&prop::Properties,n:usize,copyable:bool)->View{
    let f=prop::formula(p,n,copyable);let mut v=blank();v.possible=f.possible;v.holds=prop::holds(p,n,copyable);v.count=f.requirements.count;
    let mut i=0usize;while i<f.requirements.count{let q=prop::requirement(p,f.requirements.start+i);let r=Req{parameter:q.parameter,copyable:q.copyable};
        if i==0{v.a=r;}else if i==1{v.b=r;}else if i==2{v.c=r;}else if i==3{v.d=r;}else{v.overflow=true;}i=i+1;}return v;
}
fn main()->Output{
    let mut b=vec_new::<u8>();let mut o=Output{found:false,failed:None,copyable:blank(),discardable:blank()};
    if io_read_input(&mut b)!=0 || vec_len(&b)<8{return o;}
    let mut at=0usize;let mut scale=1usize;let mut i=0usize;
    while i<8{at=at+(vec_get_copy(&b,i) as usize)*scale;if i<7{scale=scale*256;}i=i+1;}
    let mut raw=vec_new::<u8>();while i<vec_len(&b){match vec_try_push(&mut raw,vec_get_copy(&b,i)){None=>{},Some(_)=>{return o;},};i=i+1;}
    match text::from_bytes(raw){Err(_)=>{},Ok(s)=>{match prop::analyze(s){
        Err(e)=>{o.failed=Some(e);},Ok(p)=>{i=0;while i<prop::count(&p){if prop::syntax(&p,i).name.start==at{o.found=true;o.copyable=view(&p,i,true);o.discardable=view(&p,i,false);return o;}i=i+1;}},
    };},};return o;
}"""


def expected(case):
    def view(f=None):
        f=f or dict(possible=False,holds=False,requirements=[])
        reqs=f['requirements']
        require(len(reqs)<=4,'observer capacity exceeded')
        return dict(possible=f['possible'],holds=f['holds'],count=len(reqs),overflow=False,
                    **{k:reqs[i] if i<len(reqs) else dict(parameter=0,copyable=False) for i,k in enumerate('abcd')})
    e=case['expected'];failure={'None':True}
    if 'error' in e:
        f=e['error'];offset=sum(len(x)+1 for x in case['source'].encode().split(b'\n')[:f['line']-1])+f['column']-1
        failure={'Some':dict(phase=f['phase'],code=f['code'],position=dict(byte_offset=offset,line=f['line'],column=f['column']))}
    return protocol.returned(dict(found='error' not in e,failed=failure,copyable=view(e.get('copyable')),discardable=view(e.get('discardable'))))


def check(case, output):
    require(protocol.exact(protocol.decode(output), expected(case)), case['id'] + ': wrong properties or diagnostic')


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', type_properties_verified=False, f0_compilation_verified=False, cases=[])
    root = recorder.directory / 'type-properties'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    folder = root / 'query'
    folder.mkdir()
    (folder / 'main.cappu').write_text(driver(), encoding='utf-8')
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix())
                        + '\nstd=' + json.dumps((COMPILER_MANIFEST.parent.parent / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
    binary = folder / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    cases = fixtures()
    inputs = []
    for case in cases:
        path = root / (case['id'] + '.cappu')
        path.write_bytes(case['source'].encode())
        payload=path.with_suffix('.bin')
        payload.write_bytes(case['probe'].to_bytes(8,'little')+case['source'].encode())
        inputs.append(payload)
        s = case['stage0']
        out = recorder.run([compiler, 'check', path], expected=s.get('exit',0 if s['status']=='ok' else 1), kind='decision_mismatch')
        if s['status']!='ok':
            require(re.findall(r'error\[(E[0-9]+)\]', out) == [s['code']], case['id'] + ': Stage 0 diagnostic changed')
    vm = vm_queries(recorder, compiler, manifest, standalone,
                    [['--input', path, '--fuel', '50000000'] for path in inputs])
    for case, path, output in zip(cases, inputs, vm):
        check(case, output)
        check(case, recorder.run([copied, '--input', path, '--fuel', '50000000'],
                                 cwd=standalone, env={**os.environ, 'PATH':''}))
        result['cases'].append(dict(id=case['id'], status='passed', input_sha256=digest(path)))
    result.update(status='passed', type_properties_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args=p.parse_args(argv)
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing','Stage 0 missing',incomplete=True)
        ctx.report['type_properties']={}
        accept(ctx.recorder,compiler,ctx.cc,ctx.report['type_properties'])
    report=verify.run_gates(args.output.resolve(),gates=(verify.Gate('type-properties',run,tools=('cc',)),),complete_acceptance=False)
    print('type-properties '+report['status']+' (properties only)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())

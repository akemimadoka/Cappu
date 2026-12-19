"""Check concrete instance layouts, erased fields and independent C11 ABI probes."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

FIXTURES = Path(__file__).parent / 'fixtures/generics/layouts.json'


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('type_layout_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('scope') == 'f0-type-layouts', 'wrong type layout scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'TL-{i:02d}' for i in range(1, 27)], 'missing layout cases')
    return cases


def driver():
    return """import compiler::type_layout as model;import compiler::source as text;
type Output={found:bool,failed:Option<model::Diagnostic>,layout:model::Layout,fields:usize,overflow:bool,o0:Option<usize>,o1:Option<usize>,o2:Option<usize>,o3:Option<usize>};
fn main()->Output{
    let mut b=vec_new::<u8>();let mut o=Output{found:false,failed:None,layout:model::Layout{known:false,size:0,alignment:0},fields:0,overflow:false,o0:None,o1:None,o2:None,o3:None};
    if io_read_input(&mut b)!=0 || vec_len(&b)<8{return o;}let mut probe=0usize;let mut scale=1usize;let mut i=0usize;
    while i<8{probe=probe+(vec_get_copy(&b,i) as usize)*scale;if i<7{scale=scale*256;}i=i+1;}
    let mut raw=vec_new::<u8>();while i<vec_len(&b){match vec_try_push(&mut raw,vec_get_copy(&b,i)){None=>{},Some(_)=>{return o;},};i=i+1;}
    match text::from_bytes(raw){Err(_)=>{},Ok(s)=>{match model::analyze(s){Err(e)=>{o.failed=Some(e);},Ok(p)=>{
        i=0;while i<model::syntax_count(&p){if model::syntax(&p,i).name.start==probe{
            let id=model::syntax_type(&p,i);let t=model::type_info(&p,id);o.found=true;o.layout=model::layout(&p,id);o.fields=t.fields.count;o.overflow=t.fields.count>4;
            if t.fields.count>0{o.o0=model::field_offset(&p,t.fields.start);}if t.fields.count>1{o.o1=model::field_offset(&p,t.fields.start+1);}if t.fields.count>2{o.o2=model::field_offset(&p,t.fields.start+2);}if t.fields.count>3{o.o3=model::field_offset(&p,t.fields.start+3);}return o;
        }i=i+1;}
    },};},};return o;
}"""


def expected(case):
    e=case['expected'];failure={'None':True}
    if 'error' in e:
        f=e['error'];offset=sum(len(x)+1 for x in case['source'].encode().split(b'\n')[:f['line']-1])+f['column']-1
        failure={'Some':dict(phase=f['phase'],code=f['code'],position=dict(byte_offset=offset,line=f['line'],column=f['column']))}
        e=dict(known=False,size=0,alignment=0,offsets=[])
    offsets=e['offsets'];require(len(offsets)<=4,'observer capacity exceeded')
    return protocol.returned(dict(found='error' not in case['expected'],failed=failure,layout={k:e[k] for k in ('known','size','alignment')},fields=len(offsets),overflow=False,
                                  **{f'o{i}':{'Some':offsets[i]} if i<len(offsets) and offsets[i] is not None else {'None':True} for i in range(4)}))


def check(case, output):
    require(protocol.exact(protocol.decode(output),expected(case)),case['id']+': wrong layout, offset, erasure or diagnostic')


def abi_source(case):
    c=case['c']
    require(c is not None,'no physical ABI case')
    code='#include <stdint.h>\n#include <stddef.h>\n#include <stdbool.h>\n#include <stdio.h>\n#include <limits.h>\n'
    code+='_Static_assert(CHAR_BIT==8 && sizeof(size_t)==8 && sizeof(void*)==8 && _Alignof(void*)==8, "F0 target mismatch");\n'
    code+=c['declarations']+'\nint main(void){printf("%zu,%zu",sizeof('+c['type']+'),_Alignof('+c['type']+'));'
    for field in c['fields']:
        code+='printf(",-" );' if field is None else 'printf(",%zu",offsetof('+c['type']+','+field+'));'
    return code+'puts("");return 0;}\n'


def abi_expected(case):
    e=case['expected']
    require(e['known'] and len(case['c']['fields'])==len(e['offsets']),'wrong ABI probe case')
    return ','.join(str(x) if x is not None else '-' for x in [e['size'],e['alignment'],*e['offsets']])



def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', type_layout_verified=False, f0_compilation_verified=False, cases=[], c_abi_probes=[])
    root = recorder.directory / 'type-layouts'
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
    # Independent C definitions are fixture data, never reconstructed from
    # the producer's metadata. sizeof/alignof/offsetof are observed at runtime.
    probes=result['c_abi_probes']
    for case in cases:
        if case['c'] is None:
            reason='diagnostic' if 'error' in case['expected'] else ('unknown_layout' if not case['expected']['known'] else 'erased_storage')
            probes.append(dict(id=case['id'],status='not_applicable',reason=reason))
            continue
        source=root/(case['id']+'-abi.c')
        binary=root/(case['id']+'-abi'+('.exe' if os.name=='nt' else ''))
        source.write_text(abi_source(case),encoding='utf-8')
        recorder.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',source,'-o',binary],kind='native_build_failure')
        output=recorder.run([binary],env={**os.environ,'PATH':''})
        require(output.strip()==abi_expected(case),case['id']+': independent C ABI differs')
        probes.append(dict(id=case['id'],status='passed'))
    result.update(status='passed', type_layout_verified=True, c_abi_probes=probes)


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
        ctx.report['type_layout']={}
        accept(ctx.recorder,compiler,ctx.cc,ctx.report['type_layout'])
    report=verify.run_gates(args.output.resolve(),gates=(verify.Gate('type-layouts',run,tools=('cc',)),),complete_acceptance=False)
    print('type-layouts '+report['status']+' (layout metadata only)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())

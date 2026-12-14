"""Verify source-preserving match syntax without claiming checked arm semantics."""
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
from compiler import verify_aggregate_parser as aggregate
from compiler import verify_tagged_parser as tagged
from compiler import verify_variant_parser as union
from compiler import verify_scalar_reference as protocol
from compiler import verify_c11
from compiler.verify_query_batch import vm_queries
from compiler.verify_lexer import COMPILER_MANIFEST,digest,position, QUERY_BUILD

FIXTURES=ROOT/'compiler/fixtures/variants/named-match-parser.json'


def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    aggregate.require(type(data.get('schema')) is int and data['schema']==1
        and data.get('component')=='named-match-parser' and data.get('range')=='C2800-C2899','wrong named match parser manifest')
    rows=data['cases']
    aggregate.require([c['id'] for c in rows]==[f'C{i}' for i in [*range(2800,2814),*range(2820,2839),*range(2840,2867)]],'missing named match parser cases')
    for c in rows:
        aggregate.require(hashlib.sha256(c['source'].encode()).hexdigest()==c['source_sha256'],'frozen match Source changed')
    return rows


def check_tokens(raw, expected):
    # These exact occurrences distinguish a continuing operator from a new
    # statement even when spelling alone would still reconstruct the same tree.
    found=sorted([e[1],*e[3]] for e in raw[1][4] if e[1] in (3,4,6,7,9))
    aggregate.require(protocol.exact(found,expected),'match continuation token spans differ')


def boundary_driver():
    return '''import compiler::parser as p;import compiler::source as text;
type Out = {statement:u8,kind:u8,token_start:usize,token_end:usize,origin_start:usize,origin_end:usize};
fn empty()->Out{return Out{statement:0,kind:0,token_start:0,token_end:0,origin_start:0,origin_end:0};}
fn main()->Out{
    let mut bytes=vec_new::<u8>();let _=io_read_input(&mut bytes);
    match text::from_bytes(bytes){
        Err(_)=>{return empty();},
        Ok(source)=>{
            match p::parse(&source){
                Err(_)=>{return empty();},
                Ok(ast)=>{
                    let mut ast=ast;let block=p::block(&ast,p::function(&ast,0).body);
                    let s=p::statement(&ast,p::link(&ast,block.start));
                    match s.item{
                        None=>{return empty();},
                        Some(root)=>{
                            let mut i=p::expression_count(&ast);
                            while i!=0{
                                i=i-1;
                                match p::pop_expression(&mut ast){
                                    None=>{return empty();},
                                    Some(e)=>{
                                        if i==root{
                                            match e.token{
                                                None=>{return empty();},
                                                Some(t)=>{return Out{statement:s.kind,kind:e.kind,token_start:t.start,token_end:t.end,origin_start:e.origin.start,origin_end:e.origin.end};},
                                            };
                                        }
                                    },
                                };
                            }
                            return empty();
                        },
                    };
                },
            };
        },
    };
}
'''


def prefix_driver():
    return '''import compiler::source as text;import compiler::typed as ordinary;import compiler::resource_flow as flow;
type Diagnostic = {phase:u8,code:u8,at:usize};type Out = {ordinary:Diagnostic,resource:Diagnostic};
fn copy(bytes:&Vec<u8>)->Option<text::Source>{let mut out=vec_new::<u8>();let mut i=0usize;while i<vec_len(bytes){
match vec_try_push(&mut out,vec_get_copy(bytes,i)){Some(_)=>{return None;},None=>{}};i=i+1;}
match text::from_bytes(out){Ok(s)=>{return Some(s);},Err(_)=>{return None;}};}
fn first(bytes:&Vec<u8>)->Diagnostic{match copy(bytes){None=>{return Diagnostic{phase:255,code:255,at:0};},Some(s)=>{
match ordinary::resolve_aggregate_types(s,64){Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return Diagnostic{phase:0,code:0,at:0};}};}};}
fn second(bytes:&Vec<u8>)->Diagnostic{match copy(bytes){None=>{return Diagnostic{phase:255,code:255,at:0};},Some(s)=>{let grants=vec_new::<flow::Grant>();
match flow::analyze(s,64,&grants){Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},Ok(_)=>{return Diagnostic{phase:0,code:0,at:0};}};}};}
fn main()->Out{let mut bytes=vec_new::<u8>();let _=io_read_input(&mut bytes);return Out{ordinary:first(&bytes),resource:second(&bytes)};}
'''


def accept_boundaries(recorder,compiler,cc,root,isolated,rows,result):
    groups=[('boundary-origin',boundary_driver(),[c for c in rows if 'root_syntax' in c]),
            ('prefix-unsupported',prefix_driver(),protocol.decode(FIXTURES.read_text(encoding='utf-8'))['prefix_guards'])]
    for name,source,cases in groups:
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text(source,encoding='utf-8')
        manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
        binary=folder/('query.exe' if os.name=='nt' else 'query');recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc, *QUERY_BUILD])
        copied=isolated/(name+binary.suffix);shutil.copy2(binary,copied)
        for c in cases:
            (folder/(c['id']+'.cappu')).write_bytes(c['source'].encode())
        vm=vm_queries(recorder,compiler,manifest,isolated,[
            ['--input',folder/(c['id']+'.cappu'),'--fuel','50000000'] for c in cases
        ])
        for c,vm_output in zip(cases,vm):
            path=folder/(c['id']+'.cappu')
            if name=='boundary-origin':
                e=c['root_syntax'];expected=dict(statement=e['statement'],kind=e['kind'],token_start=e['token'][0],token_end=e['token'][1],origin_start=e['origin'][0],origin_end=e['origin'][1])
            else:
                aggregate.require(digest(path)==c['source_sha256'],'prefix guard Source changed');expected=c['expected']
            observed=[]
            for mode,cmd in [('vm',[compiler,'run',manifest]),('native',[copied])]:
                raw=vm_output if mode=='vm' else recorder.run(
                    [*cmd,'--input',path,'--fuel','50000000'],cwd=isolated,env={**os.environ,'PATH':''})
                value=protocol.decode(raw);aggregate.require(protocol.exact(value,protocol.returned(expected)),'wrong '+name+' observation');observed.append(value)
            aggregate.require(protocol.exact(observed[0],observed[1]),'VM/native '+name+' differs')
            result.setdefault(name,[]).append(dict(id=c['id'],status='passed'))


def check_tree(raw,source,expected,metadata=None):
    aggregate.row(raw,21)
    aggregate.require(type(raw[0]) is int and raw[0]==6,'match syntax has no version six')
    observed=tagged.read_tree(raw,source)
    aggregate.require(protocol.exact(observed['base'],expected),'match AST differs from independent source tree')
    expected_metadata=metadata or dict(resources=dict(concepts=[],externals=[],type_uses=[]),
        ownership=[[],[],[],[],[]],invariants=[],match_tables=[])
    aggregate.require(protocol.exact({k:v for k,v in observed.items() if k!='base'},expected_metadata),
        'match declaration metadata differs from prior source oracle')


def negative_controls(raw,source,expected):
    mutations=[]
    def add(name,fn):
        bad=copy.deepcopy(raw);fn(bad);mutations.append((name,bad))
    add('erased-version',lambda r:r.__setitem__(0,5))
    add('boolean-version',lambda r:r.__setitem__(0,True))
    add('foreign-expression',lambda r:r[17][0].__setitem__(0,len(r[1][4])))
    add('duplicate-match',lambda r:r[17].append(copy.deepcopy(r[17][0])))
    add('orphan-arm',lambda r:r[18].append(copy.deepcopy(r[18][0])))
    add('reused-arm-id',lambda r:r[19].__setitem__(1,r[19][0]))
    add('lost-binding',lambda r:r[18][0].__setitem__(2,None))
    add('lost-operand',lambda r:r[17][0].__setitem__(4,len(r[1][4])))
    add('missing-arm-link',lambda r:r[17][0][5].__setitem__(1,0))
    add('boolean-arm-count',lambda r:r[17][0][5].__setitem__(1,True))
    add('wrong-pattern-occurrence',lambda r:r[18][0].__setitem__(0,copy.deepcopy(r[18][1][0])))
    add('wrong-keyword-token',lambda r:r[17][0].__setitem__(1,copy.deepcopy(r[18][0][0])))
    add('wrong-arrow-token',lambda r:r[18][0].__setitem__(4,copy.deepcopy(r[18][0][0])))
    add('mutable-without-borrow',lambda r:r[17][0].__setitem__(3,copy.deepcopy(r[17][0][1])))
    if raw[20]:
        add('missing-block-result',lambda r:r[20].pop())
        add('duplicate-block-result',lambda r:r[20].append(copy.deepcopy(r[20][0])))
        add('foreign-result-block',lambda r:r[20][0].__setitem__(0,len(r[1][2])))
        add('foreign-result-expression',lambda r:r[20][0].__setitem__(1,len(r[1][4])))
    for name,bad in mutations:
        try:check_tree(bad,source,expected)
        except (ValueError,IndexError,KeyError,TypeError):continue
        raise ValueError('accepted corrupt match syntax '+name)
    return [name for name,_ in mutations]


def accept(recorder,compiler,cc,result):
    rows=fixtures()
    result.update(status='incomplete',syntax_verified=False,match_semantics_verified=False,
                  user_codegen_verified=False,cases=[],guards=[],controls=[])
    root=recorder.directory/'named-match-parser';root.mkdir()
    isolated=root/'standalone';isolated.mkdir()
    suffix='.exe' if os.name=='nt' else ''
    parser=root/('parser'+suffix)
    recorder.run([compiler,'build',COMPILER_MANIFEST,'-o',parser,'--cc',cc, *QUERY_BUILD])
    copied=isolated/parser.name;shutil.copy2(parser,copied)
    result['parser']=dict(c_sha256=digest(parser.with_suffix('.c')),binary_sha256=digest(copied))
    for case in rows:
        folder=root/case['id'];folder.mkdir()
        (folder/'source.cappu').write_bytes(case['source'].encode())
    vm={}
    for rejected in (False,True):
        cases=[c for c in rows if bool(c['expected'].get('diagnostic'))==rejected]
        outputs=vm_queries(recorder,compiler,COMPILER_MANIFEST,isolated,[
            ['--input',root/c['id']/'source.cappu','--output',root/c['id']/'vm.json','--fuel',str(c.get('fuel',50000000))]
            for c in cases
        ],expected=13 if rejected else 0)
        vm.update((c['id'],output) for c,output in zip(cases,outputs))
    for case in rows:
        folder=root/case['id'];source=folder/'source.cappu'
        error=case['expected'].get('diagnostic');seen=[]
        for mode,cmd in [('vm',[compiler,'run',COMPILER_MANIFEST]),('native',[copied])]:
            target=folder/(mode+'.json')
            raw=vm[case['id']] if mode=='vm' else recorder.run(
                [*cmd,'--input',source,'--output',target,'--fuel',str(case.get('fuel',50000000))],
                expected=13 if error else 0,cwd=isolated,env={**os.environ,'PATH':''})
            verify_c11.check_driver(case['id'],raw,3 if error else 0,error['code'] if error else 0,
                position(source.read_bytes(),error['byte_offset']) if error else None)
            aggregate.require(target.exists()==(not error),'wrong match AST output presence')
            if not error:
                tree=protocol.decode(target.read_text(encoding='utf-8'));check_tree(tree,source.read_bytes(),case['expected'],case.get('metadata'))
                if 'syntax_tokens' in case:check_tokens(tree,case['syntax_tokens'])
                seen.append(target.read_bytes())
                if case['id'] in ('C2800','C2833') and mode=='native':
                    result['controls'].extend(case['id']+'-'+name for name in negative_controls(tree,source.read_bytes(),case['expected']))
        if not error:aggregate.require(seen[0]==seen[1],'VM/native match AST bytes differ')
        result['cases'].append(dict(id=case['id'],status='passed',source_sha256=digest(source),
            output_sha256=None if error else digest(folder/'native.json')))
    project=root/'guard';project.mkdir()
    (project/'main.cappu').write_text(union.guard_driver(),encoding='utf-8',newline='\n')
    manifest=project/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8',newline='\n')
    binary=project/('guard'+suffix);recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc, *QUERY_BUILD])
    guarded=isolated/binary.name;shutil.copy2(binary,guarded)
    result['guard_consumer']=dict(c_sha256=digest(binary.with_suffix('.c')),binary_sha256=digest(guarded))
    guard_cases=[c for c in rows if 'guard_at' in c]
    guard_vm=vm_queries(recorder,compiler,manifest,isolated,[
        ['--input',root/c['id']/'source.cappu','--fuel',str(c.get('fuel',50000000))] for c in guard_cases
    ])
    for case,vm_output in zip(guard_cases,guard_vm):
        expected=dict(ordinary=dict(phase=1,code=10,at=case.get('ordinary_guard_at',case['guard_at'])),
                      signature=dict(phase=2,code=10,at=case['guard_at']),checked=dict(phase=2,code=10,at=case['guard_at']))
        if 'semantic_guard' in case:
            expected['signature']=case['semantic_guard']
            expected['checked']=case['semantic_guard']
        expected['checked']=case.get('checked_guard',expected['checked'])
        source=root/case['id']/'source.cappu'
        for mode,cmd in [('vm',[compiler,'run',manifest]),('native',[guarded])]:
            raw=vm_output if mode=='vm' else recorder.run(
                [*cmd,'--input',source,'--fuel',str(case.get('fuel',50000000))],cwd=isolated,env={**os.environ,'PATH':''})
            aggregate.require(protocol.exact(protocol.decode(raw),protocol.returned(expected)),case['id']+' match owner factory boundary differs')
        result['guards'].append(case['id'])
    accept_boundaries(recorder,compiler,cc,root,isolated,rows,result)
    result.update(status='passed',syntax_verified=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',type=Path,required=True)
    p.add_argument('--cc');p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=600)
    args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        tool=args.cappu.resolve()
        if not tool.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool),match_manifest_sha256=digest(FIXTURES),named_match_parser={})
        accept(ctx.recorder,tool,ctx.cc,ctx.report['named_match_parser'])
    previous=os.environ.get('CC')
    try:
        if args.cc:os.environ['CC']=args.cc
        report=verify.run_gates((args.output or ROOT/'build/named-match-parser'/uuid.uuid4().hex).resolve(),args.timeout,
            gates=(verify.Gate('named-match-parser',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Named match parser',report['status'],'(syntax only, not checked arms or execution)')
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':raise SystemExit(main())

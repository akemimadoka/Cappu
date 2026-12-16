"""One runtime-input native query for each legacy parser/binding/typed gate.

The observation records retain the legacy ABI. Capacities cover the complete
fixture set; counts above capacity explicitly fail before any row is read.
Padding is checked, never treated as a substitute for missing actual rows.
Source oracles and their AST/binding/IR comparison functions stay independent.

The typed query deliberately shares verify_control_ir.driver(), CAPS, TABLES,
and ZERO as its observation ABI. Changes there also affect f0-typed: keep this
module's adaptation and padding checks in sync and rerun both typed and
control-IR acceptance when that ABI changes.
"""
import json
import os
import re
import shutil

from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, LexerFailure, digest, fixtures
from compiler import verify_protocol as protocol
from compiler.verify_query_batch import vm_queries

TOKEN='lex::Token{kind:0,start:0,end:0}'
RANGE='parser::Range{start:0,count:0}'
POSITION='text::Position{byte_offset:0,line:0,column:0}'
EXPRESSION='parser::Expression{kind:0,token:None,left:0,right:0,arguments:'+RANGE+',origin:'+TOKEN+'}'
SIGNATURE='bind::Signature{name:'+TOKEN+',parameters:'+RANGE+',result_type:0,body:0}'
PARAMETER='bind::Parameter{name:'+TOKEN+',type_id:0}'


def require(value,message):
    if not value:
        raise LexerFailure('outcome_mismatch',message)


def replace_once(text,before,after):
    require(text.count(before)==1,'query generation anchor changed')
    return text.replace(before,after,1)


def safe_query(name,owner,ty,count,expression,zero):
    return f'fn {name}(p:&{owner},i:usize)->{ty}{{if i<{count}{{return {expression};}}return {zero};}}'


def parser_driver(cases):
    from compiler import verify_parser as parser
    caps={name:max(parser.sizes(c['expected'])[name] for c in cases) for name in parser.ARENAS}
    text=parser.driver({'expected':{}},b'',observation_sizes=caps)
    text='import compiler::lexer as lex;\n'+text
    text=replace_once(text,'let mut bytes=vec_new::<u8>();',
                      'let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(255,0);}')
    text=re.sub(r'(parser::\w+_count\(&ast\)) < (\d+)',r'\1 > \2',text)
    specs={
        'functions':('parser::Function','function','parser::Function{name:'+TOKEN+',parameters:'+RANGE+',result_type:None,body:0,type_parameters:'+RANGE+'}'),
        'parameters':('parser::Parameter','parameter','parser::Parameter{name:'+TOKEN+',type_name:'+TOKEN+'}'),
        'blocks':('parser::Range','block',RANGE),
        'statements':('parser::Statement','statement','parser::Statement{kind:0,item:None,byte_offset:0,name:None,type_name:None,then_block:None,else_block:None}'),
        'links':('usize','link','0'),
        'reference_types':('parser::ReferenceType','reference_type',
            'parser::ReferenceType{type_name:'+TOKEN+',borrow:'+TOKEN+',mutable:None,open:None,close:None}'),
    }
    helpers=[]
    for arena,(ty,accessor,zero) in specs.items():
        for i in range(caps[arena]):
            text=replace_once(text,f'parser::{accessor}(&ast,{i})',f'q_{accessor}(&ast,{i})')
        helpers.append(safe_query('q_'+accessor,'parser::Ast',ty,f'parser::{arena[:-1]}_count(p)',f'parser::{accessor}(p,i)',zero))
    # The AST is drained in descending index order. Skip padding without
    # popping so each remaining expression keeps its original arena index.
    for i in reversed(range(caps['expressions'])):
        text=replace_once(text,f'e{i}:parser::pop_expression(&mut ast)',f'e{i}:q_expression(&mut ast,{i})')
    helpers.append('fn q_expression(p:&mut parser::Ast,i:usize)->Option<parser::Expression>{if i<parser::expression_count(p){return parser::pop_expression(p);}return None;}')
    return text+'\n'+'\n'.join(helpers),caps


def binding_driver(cases):
    from compiler import verify_binding as binding
    caps={'functions':max(len(c['expected'].get('functions',[])) for c in cases),
          'parameters':max(sum(len(f['params']) for f in c['expected'].get('functions',[])) for c in cases),
          'bindings':max(len(c['expected'].get('bindings',[])) for c in cases),
          'targets':max(len(c['expected'].get('targets',[])) for c in cases)}
    fake=[{'params':[]} for _ in range(caps['functions'])]
    fake[0]['params']=[None]*caps['parameters']
    case={'expected':{'functions':fake,'bindings':[None]*caps['bindings'],'targets':[None]*caps['targets']}}
    text='import compiler::lexer as lex;\n'+binding.driver(case,b'')
    text=replace_once(text,'let mut bytes=vec_new::<u8>();',
                      'let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(1,255,zero);}')
    text=re.sub(r'(bind::\w+_count\(&program\))<(\d+)',r'\1>\2',text)
    observation='Observation{binding:bind::Binding{expression:0,function:0,token:'+TOKEN+',kind:0,index:0},expression:'+EXPRESSION+',position:'+POSITION+',declared_at:0}'
    target='TargetObservation{target:bind::Target{statement:0,kind:0,index:0},at:0,declared_at:0}'
    specs=[('functions','function','bind::Signature','bind::function(p,i)',SIGNATURE),
           ('parameters','parameter','bind::Parameter','bind::parameter(p,i)',PARAMETER),
           ('bindings','inspect','Observation','inspect(p,i)',observation),
           ('functions','dependency','usize','bind::dependency(p,i)','0'),
           ('targets','inspect_target','TargetObservation','inspect_target(p,i)',target)]
    helpers=[]
    for arena,name,ty,expression,zero in specs:
        original=name if name.startswith('inspect') else 'bind::'+name
        for i in range(caps[arena]):
            text=replace_once(text,f'{original}(&program,{i})',f'q_{name}(&program,{i})')
        counter={'bindings':'binding','targets':'target'}.get(arena,arena[:-1])
        helpers.append(safe_query('q_'+name,'bind::Program',ty,f'bind::{counter}_count(p)',expression,zero))
    return text+'\n'+'\n'.join(helpers),caps


def typed_driver(cases):
    from compiler import verify_control_ir as control
    # This is the existing control-IR observation ABI, including origins and
    # locals. Ordinary scalar rows are projected back into their old names.
    caps=dict(control.CAPS)
    for c in cases:
        e=c['expected']
        for name in caps:
            count=len(e.get('types',[])) if name in {'nodes','origins'} else len(e.get('functions',[])) if name=='functions' else e.get(name,0)
            require(count<=caps[name],c['id']+' exceeds the existing typed query ABI')
    text=control.driver()
    before='if status!=0{return Output'
    require(before in text,'typed query input status anchor changed')
    marker='match text::from_bytes(bytes)'
    width='''if vec_len(&bytes)==0{return Output{data:None,error:Some(typed::Diagnostic{phase:0,code:255,position:text::Position{byte_offset:0,line:1,column:1}})};}
let bits=vec_get_copy(&bytes,0);let mut at=1usize;while at<vec_len(&bytes){let b=vec_get_copy(&bytes,at);vec_set_copy(&mut bytes,at-1,b);at=at+1;}let _=vec_pop(&mut bytes);
'''
    text=replace_once(text,marker,width+marker)
    text=replace_once(text,'typed::analyze(source,64)','typed::analyze(source,bits)')
    counters={'nodes':'node','steps':'step','functions':'function','parameters':'parameter','locals':'local','links':'link','origins':'node'}
    guard='||'.join(f'typed::{counters[n]}_count(&p)>{size}' for n,size in caps.items())
    text=replace_once(text,'Ok(p)=>{return Output',
                      'Ok(p)=>{if '+guard+'{return Output{data:None,error:Some(typed::Diagnostic{phase:3,code:253,position:text::Position{byte_offset:0,line:1,column:1}})};}return Output')
    return text,caps


def padding_rows(component):
    if component=='typed':
        from compiler import verify_control_ir as control
        return {name:control.ZERO[accessor] for name,_,_,accessor in control.TABLES}
    token=dict(kind=0,start=0,end=0);span=dict(start=0,count=0);none={'None':True}
    if component=='parser':
        return dict(functions=dict(name=token,parameters=span,result_type=none,body=0,type_parameters=span),
                    parameters=dict(name=token,type_name=token),blocks=span,
                    statements=dict(kind=0,item=none,byte_offset=0,name=none,type_name=none,then_block=none,else_block=none),
                    expressions=none,links=0,
                    reference_types=dict(type_name=token,borrow=token,mutable=none,open=none,close=none))
    return dict(functions=dict(name=token,parameters=span,result_type=0,body=0),
                parameters=dict(name=token,type_id=0),
                bindings=dict(binding=dict(expression=0,function=0,token=token,kind=0,index=0),
                    expression=dict(kind=0,token=none,left=0,right=0,arguments=span,origin=token),
                    position=dict(byte_offset=0,line=0,column=0),declared_at=0),
                targets=dict(target=dict(statement=0,kind=0,index=0),at=0,declared_at=0))


def adapt(component,case,output,caps):
    require(type(output) is dict and protocol.exact(output,protocol.returned(output.get('value'))),'wrong query envelope')
    value=output['value'];require(type(value) is dict,'wrong query value')
    key='tree' if component=='parser' else 'data'
    error='error' if component=='typed' else 'failure'
    require(set(value)=={key,error},'wrong query fields')
    owner=value[key]
    if protocol.exact(owner,{'None':True}):
        require(type(value[error]) is dict and set(value[error])=={'Some'},'missing failed query diagnostic')
        return output
    require(type(owner) is dict and set(owner)=={'Some'} and protocol.exact(value[error],{'None':True}),'wrong query owner result')
    data=owner['Some'];require(type(data) is dict,'wrong query owner data')
    prefixes={'parser':{'functions':'f','parameters':'p','blocks':'b','statements':'s','expressions':'e','links':'l','reference_types':'r'},
              'binding':{'functions':'f','parameters':'p','bindings':'b','targets':'t'},
              'typed':{'nodes':'n','steps':'s','functions':'f','parameters':'p','locals':'l','links':'a','origins':'o'}}[component]
    extras={'parser':set(),'binding':{'source_length'},'typed':{'bits','labels'}}[component]
    keys=set(caps)|extras|{prefix+str(i) for name,prefix in prefixes.items() for i in range(caps[name])}
    if component=='binding':keys|={'o'+str(i) for i in range(caps['functions'])}
    require(set(data)==keys,'wrong query table keys')
    for name in extras:require(type(data[name]) is int and data[name]>=0,'invalid query metadata')
    zero=padding_rows(component)
    for name,prefix in prefixes.items():
        count=data[name];require(type(count) is int and 0<=count<=caps[name],'query capacity exceeded')
        for i in range(count,caps[name]):require(protocol.exact(data[prefix+str(i)],zero[name]),'wrong query padding')
    if component=='binding':
        for i in range(data['functions'],caps['functions']):require(protocol.exact(data['o'+str(i)],0),'nonzero dependency padding')
    if component=='typed' and not case.get('control_ir'):
        projected={name:data[name] for name in ['bits','labels','nodes','steps','functions','parameters','links']}
        for name,prefix in [('nodes','n'),('steps','s'),('functions','f'),('parameters','p'),('links','l')]:
            source='a' if name=='links' else prefix
            projected.update({prefix+str(i):data[source+str(i)] for i in range(data[name])})
        return protocol.returned({'data':{'Some':projected},'error':{'None':True}})
    return output


def accept_queries(recorder,binary,cc,component,check):
    cases=fixtures(component)
    text,caps={'parser':parser_driver,'binding':binding_driver,'typed':typed_driver}[component](cases)
    root=recorder.directory/('f0-'+component+'-query');root.mkdir()
    (root/'main.cappu').write_text(text,encoding='utf8',newline='\n');manifest=root/'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8',newline='\n')
    recorder.run([binary,'check',COMPILER_MANIFEST],kind='decision_mismatch')
    artifact=root/(component+'-query'+('.exe' if os.name=='nt' else ''))
    recorder.run([binary,'build',manifest,'-o',artifact,'--cc',cc,*QUERY_BUILD],kind='native_build_failure')
    require(artifact.is_file() and artifact.with_suffix('.c').is_file(),'missing query build artifacts')
    isolated=root/'standalone';isolated.mkdir();copied=isolated/artifact.name;shutil.copy2(artifact,copied)
    binary_sha=digest(copied);c_sha=digest(artifact.with_suffix('.c'))
    prepared=[]
    for case in cases:
        directory=recorder.directory/('f0-'+component+'-'+case['id']);directory.mkdir()
        source=case['source'].encode('utf8') if 'source' in case else bytes(case['source_bytes'])
        (directory/'input.bin').write_bytes(source);payload=source
        if component=='typed':payload=bytes([case.get('target_bits',64)])+source
        path=directory/'query-input.bin';path.write_bytes(payload)
        if 'bootstrap_accepts' in case or 'bootstrap_decision' in case:
            require(not ('bootstrap_accepts' in case and 'bootstrap_decision' in case),'ambiguous bootstrap decision')
            if 'bootstrap_accepts' in case:require(type(case['bootstrap_accepts']) is bool,'bootstrap_accepts must be boolean')
            decision=case.get('bootstrap_decision','accepted' if case.get('bootstrap_accepts') else 'invalid')
            require(type(decision) is str and decision in {'accepted','invalid','unsupported'},'invalid bootstrap decision')
            control=directory/'source.cappu';control.write_bytes(source)
            recorder.run([binary,'check',control],expected={'accepted':0,'invalid':1,'unsupported':2}[decision],kind='decision_mismatch')
        options=['--heap-budget',str(case['heap_budget'])] if 'heap_budget' in case else []
        if 'fuel' in case:options+=['--fuel',str(case['fuel'])]
        prepared.append((case,directory,source,path,options))
    vm_outputs=vm_queries(recorder,binary,manifest,isolated,
                          [['--input',path,*options] for _,_,_,path,options in prepared],
                          kind='execution_failure')
    records=[]
    for (case,directory,source,path,options),vm_raw in zip(prepared,vm_outputs):
        observations=[]
        for mode,command in [('vm',[binary,'run',manifest]),('native',[copied])]:
            output=vm_raw if mode=='vm' else recorder.run([*command,'--input',path,*options],cwd=isolated,
                env={**os.environ,'PATH':''},kind='execution_failure')
            raw=protocol.decode(output,LexerFailure)
            (directory/(mode+'.json')).write_text(json.dumps(raw,ensure_ascii=False)+'\n',encoding='utf8')
            observed=adapt(component,case,raw,caps);check(case,source,observed);observations.append((raw,observed))
        require(protocol.exact(observations[0][0],observations[1][0]) and protocol.exact(observations[0][1],observations[1][1]),case['id']+' query backends disagree')
        records.append({'id':case['id'],'status':'passed','input_sha256':digest(directory/'input.bin'),
                        'binary_sha256':binary_sha,'c_sha256':c_sha,
                        'directory':directory.name,'outcome':observations[1][1]['value']})
    (root/'summary.json').write_text(json.dumps({'component':component,'native_builds':1,'cases':len(records),
        'capacities':caps,'overflow':'explicit failure; no truncation','source_oracles_unchanged':True},indent=2)+'\n',encoding='utf8')
    return records

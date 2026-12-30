"""Observe resource body names; never claim capability flow or C11 verification."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD
from compiler.verify_resource_signatures import TOKEN, RANGE
from compiler.verify_aggregate_binding import EXPR, BINDING, TARGET, SYNTAX_INIT

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/binding.json'
STATEMENT = dict(kind=0,item={'None':True},byte_offset=0,name={'None':True},type_name={'None':True},then_block={'None':True},else_block={'None':True})
FIELD = dict(name=TOKEN,type_name=TOKEN,embedded=False,visibility=0)
TABLES = [
    ('functions','f','resource::Function','function_count','function',8,dict(name=TOKEN,parameters=RANGE,result_use={'None':True},body=0,external=False)),
    ('parameters','p','resource::Parameter','parameter_count','parameter',16,dict(name=TOKEN,type_use=0)),
    ('declarations','d','parser::Aggregate','declaration_count','declaration',8,dict(kind=0,name=TOKEN,fields=RANGE,copy={'None':True},type_parameters=RANGE)),
    ('fields','v','parser::Field','field_count','field_syntax',32,FIELD),
    ('bindings','b','common::Binding','binding_count','binding',48,BINDING),
    ('targets','t','common::Target','target_count','target',16,TARGET),
    ('expressions','e','parser::Expression','expression_count','expression_at',64,EXPR),
    ('statements','s','parser::Statement','statement_count','statement',32,STATEMENT),
    ('constructors','c','r::Constructor','constructor_count','constructor',16,dict(expression=0,declaration=0,initializers=RANGE)),
    ('initializers','i','Init','initializer_count','q_initializer',32,dict(syntax=SYNTAX_INIT,field=FIELD,value=EXPR,field_index=0)),
    ('order','o','usize','function_count','dependency',8,0),
]


def require(value, message):
    if not value: raise ValueError(message)


def driver():
    t='lex::Token{kind:0,start:0,end:0}';rg='parser::Range{start:0,count:0}'
    ex='parser::Expression{kind:0,token:None,left:0,right:0,arguments:'+rg+',origin:'+t+'}'
    field='parser::Field{name:'+t+',type_name:'+t+',embedded:false,visibility:0}'
    zeros = dict(functions='resource::Function{name:'+t+',parameters:'+rg+',result_use:None,body:0,external:false}',parameters='resource::Parameter{name:'+t+',type_use:0}',
                 declarations='parser::Aggregate{kind:0,name:'+t+',fields:'+rg+',copy:None,type_parameters:'+rg+'}',fields=field,
                 bindings='common::Binding{expression:0,function:0,token:'+t+',kind:0,index:0}',targets='common::Target{statement:0,kind:0,index:0}',expressions=ex,
                 statements='parser::Statement{kind:0,item:None,byte_offset:0,name:None,type_name:None,then_block:None,else_block:None}',
                 constructors='r::Constructor{expression:0,declaration:0,initializers:'+rg+'}',
                 initializers='Init{syntax:parser::Initializer{name:'+t+',value:0},field:'+field+',value:'+ex+',field_index:0}',order='0')
    fields, values, helpers, limits = [], [], [], []
    for n,prefix,ty,count,get,cap,_ in TABLES:
        fields.append(n+':usize');values.append(n+':r::'+count+'(p)');limits.append('r::'+count+'(&p)>'+str(cap))
        call=('q_initializer(p,i)' if n=='initializers' else 'r::'+get+'(p,i)')
        helpers.append('fn q_'+prefix+'(p:&r::Bound,i:usize)->'+ty+'{if i<r::'+count+'(p){return '+call+';}return '+zeros[n]+';}')
        for i in range(cap):fields.append(prefix+str(i)+':'+ty);values.append(prefix+str(i)+':q_'+prefix+'(p,'+str(i)+')')
    return ('import compiler::resource_bind as r;import compiler::resource_types as resource;import compiler::bind as common;import compiler::parser as parser;import compiler::lexer as lex;import compiler::source as text;'
            'type Init = {syntax:parser::Initializer,field:parser::Field,value:parser::Expression,field_index:usize};'
            'fn q_initializer(p:&r::Bound,i:usize)->Init{let init=r::initializer(p,i);return Init{syntax:r::initializer_syntax(p,init.syntax),field:r::field_syntax(p,init.field),value:r::expression_at(p,init.value),field_index:init.field};}'
            + 'type Data = {'+','.join(fields)+'};type Output = {data:Option<Data>,error:Option<r::Diagnostic>};'
            + ''.join(helpers)+'fn collect(p:&r::Bound)->Data{return Data{'+','.join(values)+'};}'
            + 'fn failure(code:u8)->Output{return Output{data:None,error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            + 'fn main()->Output{let mut b=vec_new::<u8>();let status=io_read_input(&mut b);if status!=0{return failure(status);}match text::from_bytes(b){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s){Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{if '
            + '||'.join(limits)+'{return failure(253);}return Output{data:Some(collect(&p)),error:None};},}},};}')


def expand(raw):
    data, keys = {}, set()
    for name,prefix,_,_,_,cap,zero in TABLES:
        count=raw[name];keys.add(name)
        require(type(count) is int and 0<=count<=cap,'binding observer capacity exceeded')
        rows=[]
        for i in range(cap):
            key=prefix+str(i);keys.add(key)
            if i<count:rows.append(raw[key])
            else:require(protocol.exact(raw[key],zero),'nonzero unused binding row')
        data[name]=rows
    require(set(raw)==keys,'wrong binding observer keys')
    for decl in data['declarations']:
        require(protocol.exact(decl.get('type_parameters'), RANGE), 'unexpected aggregate type parameters')
    return data


def normalize(d,source):
    def index(i,rows):
        require(type(i) is int and 0<=i<len(rows),'invalid binding reference');return rows[i]
    def tok(t):
        require(set(t)=={'kind','start','end'} and all(type(v) is int for v in t.values()) and t['kind']==1 and 0<=t['start']<t['end']<=len(source),'invalid binding token')
        return t['start']
    def span(r,rows):
        require(set(r)=={'start','count'} and all(type(v) is int and v>=0 for v in r.values()) and r['start']+r['count']<=len(rows),'invalid binding range')
        return list(range(r['start'],r['start']+r['count']))
    def option(v):
        if set(v)=={'Some'}:return v['Some']
        require(protocol.exact(v,{'None':True}),'invalid syntax option');return None
    def syntax_token(t):
        require(set(t)=={'kind','start','end'} and all(type(v) is int for v in t.values())
                and t['kind'] in {1,2,3} and 0<=t['start']<t['end']<=len(source),'invalid syntax token')
        return [t['kind'],t['start'],t['end']]
    parameters=[]
    for p in d['parameters']:
        require(set(p)=={'name','type_use'} and type(p['type_use']) is int and p['type_use']>=0,'invalid parameter type use')
        tok(p['name']);parameters.append([*syntax_token(p['name']),p['type_use']])
    functions=[tok(f['name']) for f in d['functions']]
    functions_meta=[]
    for f in d['functions']:
        require(set(f)=={'name','parameters','result_use','body','external'},'wrong function metadata keys')
        span(f['parameters'],d['parameters'])
        require(type(f['external']) is bool and type(f['body']) is int and f['body']>=0,'invalid bound function metadata')
        result=option(f['result_use'])
        require(result is None or type(result) is int and result>=0,'invalid function result type use')
        functions_meta.append(dict(byte_offset=tok(f['name']),name_end=f['name']['end'],external=f['external'],body=f['body'],
                                   parameters=f['parameters'],result_use=result))
    expressions=[]
    for e in d['expressions']:
        require(set(e)=={'kind','token','left','right','arguments','origin'} and type(e['kind']) is int and 1<=e['kind']<=8,'invalid expression metadata')
        require(all(type(e[k]) is int and e[k]>=0 for k in ('left','right')),'invalid expression children')
        args=e['arguments'];require(set(args)=={'start','count'} and all(type(v) is int and v>=0 for v in args.values()),'invalid expression argument range')
        expressions.append([e['kind'],*syntax_token(option(e['token'])),e['left'],e['right'],args['start'],args['count'],*syntax_token(e['origin'])])
    bindings=[];seen=set();by_expr={}
    for b in d['bindings']:
        require(type(b['kind']) is int and b['kind'] in {1,2,3,4},'invalid binding kind')
        e=index(b['expression'],d['expressions']);require(b['expression'] not in seen,'duplicate static binding');seen.add(b['expression']);by_expr[b['expression']]=b
        require(e['kind']==2 and protocol.exact(option(e['token']),b['token']),'binding attached to wrong expression')
        f=index(b['function'],d['functions']);at=tok(b['token']);decl=0
        if b['kind']==1:
            ids=span(f['parameters'],d['parameters']);p=d['parameters'][index(b['index'],ids)];decl=tok(p['name'])
        elif b['kind']==2:decl=tok(index(b['index'],d['functions'])['name'])
        elif b['kind']==4:
            local=index(b['index'],d['statements']);require(local['kind'] in {4,5},'binding target is not a local');decl=tok(option(local['name']))
        else:
            require(type(b['index']) is int and b['index'] in {0,1} and source[b['token']['start']:b['token']['end']]==(b'true' if b['index'] else b'false'),'wrong boolean binding')
        bindings.append(dict(byte_offset=at,function_byte=tok(f['name']),kind=b['kind'],declared_at=decl,value=b['index'] if b['kind']==3 else 0))
    order=d['order'];require(all(type(i) is int for i in order) and sorted(order)==list(range(len(functions))),'invalid dependency permutation')
    ranks={f:i for i,f in enumerate(order)}
    for eid,e in enumerate(d['expressions']):
        if e['kind']==2:require(eid in by_expr,'name expression is unbound')
        if e['kind']==4:
            require(e['left'] in by_expr and by_expr[e['left']]['kind']==2,'call lacks direct function binding')
            b=by_expr[e['left']];require(ranks[b['index']]<ranks[b['function']],'dependency does not precede caller')
    targets=[]
    for t in d['targets']:
        s=index(t['statement'],d['statements']);local=index(t['index'],d['statements'])
        require(t['kind']==4 and s['kind'] in {6,9} and local['kind']==5,'wrong assignment owner')
        targets.append(dict(byte_offset=s['byte_offset'],declared_at=tok(option(local['name']))))
    constructors=[];used_inits=set()
    for c in d['constructors']:
        e=index(c['expression'],d['expressions']);require(e['kind']==5,'constructor is not a record expression')
        declaration=index(c['declaration'],d['declarations']);token=option(e['token'])
        require(source[token['start']:token['end']]==source[declaration['name']['start']:declaration['name']['end']],'wrong constructor declaration')
        field_ids=span(declaration['fields'],d['fields'])
        init_rows=[];seen_fields=set()
        for i in span(c['initializers'],d['initializers']):
            require(i not in used_inits,'reused initializer');used_inits.add(i)
            q=d['initializers'][i]
            require(type(q['field_index']) is int and q['field_index'] in field_ids and q['field_index'] not in seen_fields,'initializer has wrong field owner')
            seen_fields.add(q['field_index'])
            require(protocol.exact(index(q['field_index'],d['fields']),q['field']),'wrong initializer field metadata')
            name=q['syntax']['name'];field=q['field']['name']
            require(source[name['start']:name['end']]==source[field['start']:field['end']],'wrong constructor field')
            require(protocol.exact(index(q['syntax']['value'],d['expressions']),q['value']),'initializer value mismatch')
            init_rows.append(dict(name_byte=tok(q['syntax']['name']),field_byte=tok(q['field']['name']),value_byte=q['value']['origin']['start']))
        require(len(init_rows)==e['arguments']['count']==len(field_ids),'constructor initializer count differs')
        constructors.append(dict(byte_offset=e['origin']['start'],declaration_byte=tok(declaration['name']),initializers=init_rows))
    require(len(used_inits)==len(d['initializers']),'unreferenced initializer')
    return dict(functions=functions_meta,parameters=parameters,expressions=expressions,bindings=sorted(bindings,key=lambda b:b['byte_offset']),order=[functions[i] for i in order],targets=targets,constructors=sorted(constructors,key=lambda c:c['byte_offset']))


def fixtures():
    d=protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(d.get('schema')) is int and d['schema']==1 and d.get('component')=='resource-binding','wrong binding fixture schema')
    cases=d['cases'];require([c['id'] for c in cases]==[f'C{i}' for i in range(678,708)] and len({c['name'] for c in cases})==30,'missing binding cases')
    return cases


def check(case,out):
    raw=protocol.decode(out);expected=case['expected']
    if 'error' in expected:
        e=expected['error'];value=dict(data={'None':True},error={'Some':dict(phase=e['phase'],code=e['code'],position=position(case['source'].encode(),e['byte_offset']))})
        protocol.require_equal(case,raw,protocol.returned(value),'binding_diagnostic_mismatch');return None
    value=raw['value'];require(protocol.exact({**raw,'value':None},protocol.returned(None)) and set(value)=={'data','error'} and protocol.exact(value['error'],{'None':True}) and set(value['data'])=={'Some'},'wrong binding output protocol')
    data=expand(value['data']['Some']);protocol.require_equal(case,normalize(data,case['source'].encode()),expected['data'],'binding_table_mismatch');return data


def negative_controls(case,data):
    mutations=[]
    def add(label,change):
        bad=copy.deepcopy(data);change(bad);mutations.append((label,bad))
    if data['bindings']:
        add('wrong-binding-target',lambda b:b['bindings'][0].__setitem__('index',999))
        add('duplicate-name-evaluation',lambda b:b['bindings'].append(copy.deepcopy(b['bindings'][0])))
        add('unbound-name',lambda b:b['bindings'].pop())
        add('wrong-dependency-order',lambda b:b['order'].reverse())
    if data['constructors']:
        add('wrong-constructor-owner',lambda b:b['constructors'][0].__setitem__('declaration',999))
        add('wrong-initializer-field',lambda b:b['initializers'][0].__setitem__('field_index',999))
        add('duplicate-constructor-field',lambda b:b['initializers'].__setitem__(1,copy.deepcopy(b['initializers'][0])))
        add('reordered-constructor-arguments',lambda b:b['initializers'].reverse())
    add('wrong-function-body',lambda b:b['functions'][0].__setitem__('body',999))
    add('wrong-external-marker',lambda b:b['functions'][0].__setitem__('external',not b['functions'][0]['external']))
    add('wrong-result-type-use',lambda b:b['functions'][0].__setitem__('result_use',{'Some':999}))
    add('wrong-parameter-range',lambda b:b['functions'][0]['parameters'].__setitem__('start',999))
    if data['parameters']:
        add('wrong-parameter-type-use',lambda b:b['parameters'][0].__setitem__('type_use',999))
    if data['expressions']:
        at=next((i for i,e in enumerate(data['expressions']) if e['kind']==1),len(data['expressions'])-1)
        add('wrong-expression-token',lambda b:b['expressions'][at].__setitem__('token',{'Some':copy.deepcopy(b['functions'][0]['name'])}))
        add('wrong-expression-origin',lambda b:b['expressions'][at].__setitem__('origin',copy.deepcopy(b['functions'][0]['name'])))
        add('wrong-unused-expression-child',lambda b:b['expressions'][at].__setitem__('right',999))
    for label,bad in mutations:
        try:
            actual=normalize(bad,case['source'].encode())
            protocol.require_equal(case,actual,case['expected']['data'],'negative_control_mismatch')
        except (ValueError,IndexError):continue
        raise ValueError('corrupt resource binding passed: '+label)
    return [label for label,_ in mutations]


def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',body_names_bound=False,capability_flow_verified=False,cases=[])
    root=recorder.directory/'resource-binding';root.mkdir();standalone=root/'standalone';standalone.mkdir()
    (root/'main.cappu').write_bytes(driver().encode());manifest=root/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
    binary=root/('query.exe' if os.name=='nt' else 'query');recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc, *QUERY_BUILD]);copied=standalone/binary.name;shutil.copy2(binary,copied)
    result.update(binary_sha256=digest(copied),c_sha256=digest(binary.with_suffix('.c')))
    for case in fixtures():
        folder=root/case['id'];folder.mkdir();source=folder/'input.cappu';source.write_bytes(case['source'].encode());outputs=[]
        for mode in ('vm','native'):
            command=[compiler,'run',manifest] if mode=='vm' else [copied]
            out=recorder.run([*command,'--input',source,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''} if mode=='native' else None)
            data=check(case,out);outputs.append(protocol.decode(out))
            if mode=='native' and case['id'] in {'C679','C680','C695'}:
                result.setdefault('negative_controls',[]).extend(negative_controls(case,data))
                bad=protocol.decode(out);bad['value']['error']['None']=1
                try:check(case,json.dumps(bad))
                except ValueError:result.setdefault('protocol_controls',[]).append(case['id']+'-integer-none-tag')
                else:raise ValueError('nonboolean None tag passed binding protocol')
        require(protocol.exact(outputs[0],outputs[1]),'VM/native binding differs')
        result['cases'].append(dict(id=case['id'],status='passed',directory=folder.relative_to(recorder.directory).as_posix(),source_sha256=digest(source)))
    result['owner_controls']=[]
    for name,imports,bad in [
        ('scalar-backend','import compiler::c11 as c;','fn bad(p:r::Bound){let _=c::emit(&p);}'),
        ('aggregate-backend','import compiler::c11_aggregate as c;','fn bad(p:r::Bound){let _=c::emit(&p);}'),
        ('signature-is-not-bound','import compiler::resource_types as resource;','fn bad(p:resource::Signatures)->r::Bound{return p;}'),
    ]:
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text('import compiler::resource_bind as r;'+imports+bad+'fn main(){}',encoding='utf-8')
        manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
        target=folder/('forbidden.exe' if os.name=='nt' else 'forbidden')
        for command in ([compiler,'check',manifest],[compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]):
            out=recorder.run(command,expected=1);require('E2001' in out and ('Bound' in out or 'Program' in out),'wrong bound owner rejection')
            require(not target.exists() and not target.with_suffix('.c').exists(),'bound owner produced unchecked output')
        result['owner_controls'].append(name)
    folder=root/'order-scale';folder.mkdir()
    source=folder/'input.cappu'
    chain='linear concept Live{}class Ticket{}'+''.join(f'fn f{i}()->i32{{return '+(f'f{i+1}();' if i<99 else '7;')+'}' for i in range(100))+'fn main()->i32{return f0();}'
    source.write_bytes(chain.encode())
    compact=('import compiler::resource_bind as r;import compiler::source as text;type Data = {functions:usize,bindings:usize,order_ok:bool};'
             'fn main()->Data{let mut b=vec_new::<u8>();let _=io_read_input(&mut b);match text::from_bytes(b){Err(_)=>{return Data{functions:0,bindings:0,order_ok:false};},Ok(s)=>{match r::analyze(s){Err(_)=>{return Data{functions:0,bindings:0,order_ok:false};},Ok(p)=>{let mut i=0usize;let mut ok=true;while i<r::function_count(&p){let mut want=100usize;if i<100{want=99-i;}if r::dependency(&p,i)!=want{ok=false;}i=i+1;}return Data{functions:r::function_count(&p),bindings:r::binding_count(&p),order_ok:ok};},};},};}')
    (folder/'main.cappu').write_bytes(compact.encode());manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf-8')
    target=folder/('scale.exe' if os.name=='nt' else 'scale');recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]);copied_scale=standalone/target.name;shutil.copy2(target,copied_scale)
    expected=protocol.returned(dict(functions=101,bindings=100,order_ok=True))
    for command in ([compiler,'run',manifest],[copied_scale]):
        out=recorder.run([*command,'--input',source,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''} if command==[copied_scale] else None)
        require(protocol.exact(protocol.decode(out),expected),'call dependency scale observation differs')
    result['order_scale']=dict(status='passed',fuel=50000000,functions=101,bindings=100,source_sha256=digest(source),binary_sha256=digest(copied_scale),c_sha256=digest(target.with_suffix('.c')))
    from compiler import verify_instance_binding, verify_vector_binding
    result['instance_binding'] = {}
    verify_instance_binding.accept(recorder, compiler, cc, result['instance_binding'])
    result['vector_binding'] = {}
    verify_vector_binding.accept(recorder, compiler, cc, result['vector_binding'])
    result.update(status='passed',body_names_bound=True)


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',required=True,type=Path);p.add_argument('--cc');p.add_argument('--output',type=Path);p.add_argument('--timeout',type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler),resource_binding_manifest_sha256=digest(FIXTURES),resource_binding={});accept(ctx.recorder,compiler,ctx.cc,ctx.report['resource_binding'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        directory=(args.output or ROOT/'build/resource-binding'/uuid.uuid4().hex).resolve();r=verify.run_gates(directory,args.timeout,gates=(verify.Gate('resource-binding',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print(f"Resource binding {r['status']} (scoped): {directory/'report.json'}")
    return {'passed':0,'failed':1,'incomplete':2}[r['status']]


if __name__=='__main__':raise SystemExit(main())

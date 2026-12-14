"""Verify real storage identities and lexical anchors, not resource flow or cleanup."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_scalar_reference as protocol
from compiler import verify_resource_typing as typing
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD
from compiler.verify_query_batch import vm_queries

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/storage.json'
NONE = {'None': True}
RANGE = dict(start=0, count=0)
PLACE = dict(kind=0, root=0, parent=NONE, path=RANGE, type_id=0)
OBSERVED_PLACE = dict(item=PLACE, depth=0, past_end=NONE, same_self=False, same_first=False,
                      same_previous=False, **{f's{i}': 0 for i in range(8)})
SCOPE = dict(function=0, parent=NONE, members=RANGE, at=0)
OBSERVED_SCOPE = dict(item=SCOPE, statements=0, **{f's{i}': 0 for i in range(8)})
VALUE = dict(function=0, scope=0, type_id=0, place=NONE, origin=0)
BOUNDARY = dict(kind=0, function=0, scope=0, statement=NONE, value=NONE, place=NONE, at=0)
TABLES = [
    ('places', 'p', 'PlaceView', 'place_count', 'get_place', 32, OBSERVED_PLACE),
    ('values', 'v', 'r::Value', 'value_count', 'value', 64, VALUE),
    ('scopes', 's', 'ScopeView', 'scope_count', 'get_scope', 16, OBSERVED_SCOPE),
    ('members', 'm', 'usize', 'member_count', 'member', 16, 0),
    ('boundaries', 'b', 'r::Boundary', 'boundary_count', 'boundary', 64, BOUNDARY),
]
META = ('types', 'functions', 'parameters', 'locals')


def require(test, message):
    if not test:
        raise ValueError(message)


def driver(bits=64, *, wide=False):
    rg = 'parser::Range{start:0,count:0}'
    pl = 'r::Place{kind:0,root:0,parent:None,path:' + rg + ',type_id:0}'
    sc = 'r::Scope{function:0,parent:None,members:' + rg + ',at:0}'
    slots = ','.join(f's{i}:usize' for i in range(8))
    zero_slots = ','.join(f's{i}:0' for i in range(8))
    zero = dict(places='PlaceView{item:' + pl + ',depth:0,past_end:None,same_self:false,same_first:false,same_previous:false,' + zero_slots + '}',
                scopes='ScopeView{item:' + sc + ',statements:0,' + zero_slots + '}',
                values='r::Value{function:0,scope:0,type_id:0,place:None,origin:0}',
                members='0', boundaries='r::Boundary{kind:0,function:0,scope:0,statement:None,value:None,place:None,at:0}')
    fields, values = [], []
    for name, count in zip(META, ('type_count', 'function_count', 'parameter_count', 'local_count')):
        fields.append(name + ':usize'); values.append(name + ':r::' + count + '(p)')
    helpers, limits = [], []
    for name, prefix, ty, count, get, cap, _ in TABLES:
        fields.append(name + ':usize'); values.append(name + ':r::' + count + '(p)')
        limits.append('r::' + count + '(&p)>' + str(cap))
        if not wide:
            helpers.append('fn q_' + prefix + '(p:&r::Prepared,i:usize)->' + ty + '{if i<r::' + count
                           + '(p){return ' + ('' if name in ('places', 'scopes') else 'r::') + get + '(p,i);}return ' + zero[name] + ';}')
            for i in range(cap):
                fields.append(prefix + str(i) + ':' + ty); values.append(prefix + str(i) + ':q_' + prefix + '(p,' + str(i) + ')')
    if wide:
        for name, ty, expr in [('last_place', 'r::Place', 'r::place_info(p,r::place_count(p)-1)'),
                               ('last_value', 'r::Value', 'r::value(p,r::value_count(p)-1)'),
                               ('last_member', 'usize', 'r::member(p,r::member_count(p)-1)'),
                               ('last_statement', 'usize', 'r::link(p,r::scope_statements(p,0).start+r::scope_statements(p,0).count-1)')]:
            fields.append(name + ':' + ty); values.append(name + ':' + expr)
        helpers = []; limits = []
    else:
        # Statement-list capacity and path-depth capacity are observer limits,
        # not language restrictions. Inspect them before fixed-row collection.
        helpers.append('fn fits(p:&r::Prepared)->bool{let mut i=0usize;while i<r::place_count(p){if r::place_depth(p,i)>8{return false;}i=i+1;}i=0;while i<r::scope_count(p){if r::scope_statements(p,i).count>8{return false;}i=i+1;}return true;}')
        limits.append('!fits(&p)')
    view_helpers = ('type PlaceView = {item:r::Place,depth:usize,past_end:Option<usize>,same_self:bool,same_first:bool,same_previous:bool,' + slots + '};'
        + 'type ScopeView = {item:r::Scope,statements:usize,' + slots + '};'
        + 'fn step(p:&r::Prepared,i:usize,s:usize)->usize{match r::place_step(p,i,s){Some(v)=>{return v;},None=>{return 0;},};}'
        + 'fn get_place(p:&r::Prepared,i:usize)->PlaceView{let mut previous=0usize;if i!=0{previous=i-1;}return PlaceView{item:r::place_info(p,i),depth:r::place_depth(p,i),past_end:r::place_step(p,i,r::place_depth(p,i)),same_self:r::same_place(p,i,i),same_first:r::same_place(p,i,0),same_previous:r::same_place(p,i,previous),'
        + ','.join(f's{i}:step(p,i,{i})' for i in range(8)) + '};}'
        + 'fn statement(p:&r::Prepared,i:usize,s:usize)->usize{let block=r::scope_statements(p,i);if s<block.count{return r::link(p,block.start+s);}return 0;}'
        + 'fn get_scope(p:&r::Prepared,i:usize)->ScopeView{return ScopeView{item:r::scope(p,i),statements:r::scope_statements(p,i).count,'
        + ','.join(f's{i}:statement(p,i,{i})' for i in range(8)) + '};}')
    return ('import compiler::resource_storage as r;import compiler::resource_typed as typed;import compiler::source as text;import compiler::parser as parser;'
            + ('' if wide else view_helpers) + 'type Data = {' + ','.join(fields) + '};type Output = {data:Option<Data>,error:Option<typed::Diagnostic>};'
            + ''.join(helpers) + 'fn collect(p:&r::Prepared)->Data{return Data{' + ','.join(values) + '};}'
            + 'fn failure(code:u8)->Output{return Output{data:None,error:Some(typed::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            + 'fn main()->Output{let mut b=vec_new::<u8>();let status=io_read_input(&mut b);if status!=0{return failure(status);}match text::from_bytes(b){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s,'
            + str(bits) + '){Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{'
            + ('if ' + '||'.join(limits) + '{return failure(253);}' if limits else '')
            + 'return Output{data:Some(collect(&p)),error:None};},}},};}')


def expand(raw):
    data = {k: raw[k] for k in META}; keys = set(META)
    require(all(type(v) is int and v >= 0 for v in data.values()) and data['types'] >= 7, 'invalid storage metadata')
    for name, prefix, _, _, _, capacity, zero in TABLES:
        count = raw[name]; keys.add(name)
        require(type(count) is int and 0 <= count <= capacity, 'storage observer capacity exceeded')
        rows = []
        for i in range(capacity):
            key = prefix + str(i); keys.add(key); row = raw[key]
            if i >= count:
                require(protocol.exact(row, zero), 'nonzero unused storage row')
            elif name == 'scopes':
                require(type(row['statements']) is int and 0 <= row['statements'] <= 8
                        and set(row) == set(OBSERVED_SCOPE), 'invalid observed scope')
                require(all(protocol.exact(row[f's{j}'], 0) for j in range(row['statements'], 8)), 'nonzero unused scope statement')
                rows.append(dict(item=row['item'], statements=[row[f's{j}'] for j in range(row['statements'])]))
            else:
                rows.append(row)
        data[name] = rows
    require(set(raw) == keys, 'wrong storage observation keys')
    return data


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema'] == 1 and data.get('component') == 'resource-storage'
            and data.get('scope') == 'preparation-only', 'invalid resource storage manifest')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(809,829)] and len({c['name'] for c in cases}) == 20
            and sum('data' in c['expected'] for c in cases) == 12, 'missing storage controls')
    return cases


def check(case, output, *, wide=False):
    raw = protocol.decode(output); expected = case['expected']
    if 'error' in expected:
        e = expected['error']
        value = dict(data=NONE, error={'Some': dict(phase=e['phase'], code=e['code'], position=position(case['source'].encode(), e['byte_offset']))})
        protocol.require_equal(case, raw, protocol.returned(value), 'storage_diagnostic_mismatch')
        return None
    value = raw['value']
    require(protocol.exact({**raw, 'value': None}, protocol.returned(None)) and set(value) == {'data','error'}
            and protocol.exact(value['error'], NONE) and set(value['data']) == {'Some'}, 'wrong storage output protocol')
    data = value['data']['Some'] if wide else expand(value['data']['Some'])
    protocol.require_equal(case, data, expected['data'], 'storage_table_mismatch')
    return data


def scalar_paths(value, path=()):
    if isinstance(value, dict):
        for k,v in value.items(): yield from scalar_paths(v,path+(k,))
    elif isinstance(value, list):
        for k,v in enumerate(value): yield from scalar_paths(v,path+(k,))
    else:
        yield path,value


def check_typing_overlap(case, output):
    if 'error' in case['expected']:
        check(case,output)
        return
    raw=protocol.decode(output);value=raw['value']
    require(protocol.exact({**raw,'value':None},protocol.returned(None)) and set(value)=={'data','error'}
            and protocol.exact(value['error'],NONE) and set(value['data'])=={'Some'},'wrong storage overlap protocol')
    data=expand(value['data']['Some']);old=case['expected']['data']
    require(data['types']==old['types'] and len(data['values'])==len(old['nodes'])
            and data['locals']==len(old['locals']),'storage dropped body type identities')
    for i,(n,actual) in enumerate(zip(old['nodes'],data['values'])):
        require(protocol.exact(actual['type_id'],n['type_id']) and protocol.exact(actual['origin'],old['origins'][i]),'storage changed node type or origin')
        if n['kind'] in (6,13):
            require(protocol.exact(actual['place'],NONE),'syntax-only node became a temporary')
            continue
        require(set(actual['place'])=={'Some'},'value lost storage place')
        place=data['places'][actual['place']['Some']]['item']
        require(protocol.exact(place['type_id'],n['type_id']),'place lost complete type')
        if n['kind']==7:
            require(place['kind']==2 and place['root']==n['index'] and protocol.exact(place['parent'],NONE)
                    and actual['function']==old['locals'][n['index']]['function'],'local declaration storage changed')
        elif n['kind']==2:
            require(place['kind']==1 and actual['function']==n['scope'],'parameter owner changed')
        elif n['kind']!=9:
            require(place['kind']==3 and place['root']==i and protocol.exact(place['parent'],NONE),'value temporary identity changed')
    for projection in old['projections']:
        result=data['places'][data['values'][projection['node']]['place']['Some']]
        base=data['places'][data['values'][projection['base']]['place']['Some']]
        path=projection['path'];steps=[base[f's{i}'] for i in range(base['depth'])]+old['paths'][path['start']:path['start']+path['count']]
        require(result['item']['kind']==base['item']['kind'] and result['item']['root']==base['item']['root']
                and result['depth']==len(steps) and [result[f's{i}'] for i in range(result['depth'])]==steps,'storage projection changed real subobject')


def negative_controls(case, data):
    count = 0
    for path, old in scalar_paths(data):
        require(type(old) in (int,bool), 'unexpected storage scalar')
        bad = copy.deepcopy(data); target = bad
        for key in path[:-1]: target = target[key]
        target[path[-1]] = not old if type(old) is bool else old+1
        try:
            protocol.require_equal(case,bad,case['expected']['data'],'negative_storage_control')
        except ValueError:
            count += 1
        else:
            raise ValueError('corrupt storage scalar accepted: '+repr(path))
    return count


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete',storage_identities_verified=False,capability_flow_verified=False,
                  moves_verified=False,cleanup_verified=False,complete_acceptance=False,cases=[],overlap=[],scalar_mutations=0,protocol_controls=[])
    root = recorder.directory/'resource-storage'; root.mkdir()
    standalone = root/'standalone'; standalone.mkdir(); programs = {}
    for key,bits,wide in [('64',64,False),('32',32,False),('wide',64,True)]:
        folder=root/('query'+key); folder.mkdir(); (folder/'main.cappu').write_text(driver(bits,wide=wide),encoding='utf8')
        manifest=folder/'cappu.toml'; manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8')
        target=folder/('query.exe' if os.name=='nt' else 'query')
        recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD])
        copied=standalone/(f'query{key}.exe' if os.name=='nt' else f'query{key}'); shutil.copy2(target,copied)
        programs[key]=(manifest,copied)
        result['query'+key]=dict(c_sha256=digest(target.with_suffix('.c')),binary_sha256=digest(copied))
    wide_case=protocol.decode(FIXTURES.read_text(encoding='utf8'))['wide']
    prepared=[]
    for case in [*fixtures(),wide_case]:
        folder=root/case['id']; folder.mkdir(); source=folder/'input.cappu'; source.write_text(case['source'],encoding='utf8')
        wide=case['id']=='storage-wide';key='wide' if wide else str(case['bits'])
        prepared.append((case,folder,source,wide,key))
    vm_outputs={}
    for key,(manifest,_) in programs.items():
        group=[entry for entry in prepared if entry[4]==key]
        outputs=vm_queries(recorder,compiler,manifest,standalone,
                            [['--input',source,'--fuel','50000000'] for _,_,source,_,_ in group])
        for (case,_,_,_,_),raw in zip(group,outputs):vm_outputs[case['id']]=raw
    for case,folder,source,wide,key in prepared:
        manifest,copied=programs[key];outputs=[]
        for mode in ('vm','native'):
            cmd=[compiler,'run',manifest] if mode=='vm' else [copied]
            out=vm_outputs[case['id']] if mode=='vm' else recorder.run([*cmd,'--input',source,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''})
            data=check(case,out,wide=wide); outputs.append(protocol.decode(out))
            if mode=='native' and not wide and data is not None:
                result['scalar_mutations']+=negative_controls(case,data)
                bad=protocol.decode(out); bad['value']['error']['None']=1
                try: check(case,json.dumps(bad))
                except ValueError: result['protocol_controls'].append(case['id']+'-integer-none')
                else: raise ValueError('integer None tag passed storage protocol')
        require(protocol.exact(outputs[0],outputs[1]),'VM/native storage results differ')
        result['cases'].append(dict(id=case['id'],status='passed',directory=folder.relative_to(recorder.directory).as_posix(),source_sha256=digest(source)))
        if wide:
            # The same valid source exceeds several fixed observer capacities.
            manifest,copied=programs['64']
            bounded=dict(id='observer-capacity',source=case['source'],expected=dict(error=dict(phase=255,code=253,byte_offset=0)))
            for mode in ('vm','native'):
                cmd=[compiler,'run',manifest] if mode=='vm' else [copied]
                check(bounded,recorder.run([*cmd,'--input',source,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''} if mode=='native' else None))
            result['observer_capacity']='explicitly-rejected-production-accepted'
    prepared=[]
    for case in typing.fixtures():
        folder=root/('overlap-'+case['id']);folder.mkdir();source=folder/'input.cappu';source.write_text(case['source'],encoding='utf8')
        prepared.append((case,source))
    vm_outputs={}
    for key in ('64','32'):
        manifest,_=programs[key];group=[entry for entry in prepared if str(entry[0]['bits'])==key]
        outputs=vm_queries(recorder,compiler,manifest,standalone,
                            [['--input',source,'--fuel','50000000'] for _,source in group])
        for (case,_),raw in zip(group,outputs):vm_outputs[case['id']]=raw
    for case,source in prepared:
        manifest,copied=programs[str(case['bits'])];outputs=[]
        for mode in ('vm','native'):
            cmd=[compiler,'run',manifest] if mode=='vm' else [copied]
            out=vm_outputs[case['id']] if mode=='vm' else recorder.run([*cmd,'--input',source,'--fuel','50000000'],cwd=standalone,env={**os.environ,'PATH':''})
            check_typing_overlap(case,out);outputs.append(protocol.decode(out))
        require(protocol.exact(outputs[0],outputs[1]),'VM/native storage overlap differs')
        result['overlap'].append(dict(id=case['id'],status='passed',source_sha256=digest(source)))
    result['owner_controls']=[]
    for name,imports,source,code in [
        ('scalar-backend','import compiler::c11 as c;','fn bad(p:r::Prepared){let _=c::emit(&p);}','E2001'),
        ('aggregate-backend','import compiler::c11_aggregate as c;','fn bad(p:r::Prepared){let _=c::emit(&p);}','E2001'),
        ('body-is-not-prepared','import compiler::resource_typed as t;','fn bad(p:t::BodyTypes)->r::Prepared{return p;}','E2001'),
        ('private-data','','fn bad(p:&r::Prepared){let _=p.data;}','E1012'),
        ('private-body','','fn bad(p:&r::Prepared){let _=p.body;}','E1012'),
    ]:
        folder=root/name;folder.mkdir();(folder/'main.cappu').write_text('import compiler::resource_storage as r;'+imports+source+'fn main(){}',encoding='utf8')
        manifest=folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8')
        target=folder/('forbidden.exe' if os.name=='nt' else 'forbidden')
        for cmd in ([compiler,'check',manifest],[compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]):
            out=recorder.run(cmd,expected=1)
            require(code in out,'wrong storage owner rejection')
            require(not target.exists() and not target.with_suffix('.c').exists(),'unchecked owner produced output')
        result['owner_controls'].append(name)
    result.update(status='passed',storage_identities_verified=True)
    from compiler import verify_named_match_storage
    result['named_match_storage'] = {}
    verify_named_match_storage.accept(recorder, compiler, cc, result['named_match_storage'])


def main(argv=None):
    import verify
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cappu',required=True,type=Path);p.add_argument('--cc');p.add_argument('--output',type=Path)
    p.add_argument('--timeout',type=float,default=600);args=p.parse_args(argv)
    if args.timeout<=0:p.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler),storage_manifest_sha256=digest(FIXTURES),typing_overlap_manifest_sha256=digest(typing.FIXTURES),resource_storage={})
        accept(ctx.recorder,compiler,ctx.cc,ctx.report['resource_storage'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        directory=(args.output or ROOT/'build/resource-storage'/uuid.uuid4().hex).resolve()
        report=verify.run_gates(directory,args.timeout,gates=(verify.Gate('resource-storage',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print(f"Resource storage {report['status']} (preparation only): {directory/'report.json'}")
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]


if __name__=='__main__':
    raise SystemExit(main())

"""Observe finite invariant and public match syntax without asserting tag proofs."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_aggregate_parser as aggregate
from compiler import verify_resource_parser as resource
from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_parser as union
from compiler import verify_c11,verify_aggregate_c11
from compiler.verify_lexer import COMPILER_MANIFEST,digest,position, QUERY_BUILD

FIXTURES=ROOT/'compiler/fixtures/variants/tagged-parser.json'

def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf8'))
    aggregate.require(type(data.get('schema'))is int and data['schema']==1 and data.get('component')=='tagged-variant-parser'
        and data.get('range')=='C1950-C1999','wrong tagged syntax scope')
    rows=data['cases']
    aggregate.require([c['id']for c in rows]==[f'C{i}'for i in range(1950,1980)]
        and len({c['name']for c in rows})==30 and sum('invariants'in c['expected']for c in rows)==19,'incomplete tagged syntax matrix')
    for c in rows[:19]:
        aggregate.require(set(c['guards'])=={'ordinary','signature','checked'},'missing tagged declaration / body boundaries')
    return rows

def read_tree(raw,source):
    require=aggregate.require
    require(type(raw) is list and raw and type(raw[0]) is int, 'wrong finite tag AST version')
    matched = raw[0] == 6
    aggregate.row(raw,21 if matched else 17);require(raw[0] in (5,6),'wrong finite tag AST version')
    match_syntax = raw[17:21] if matched else None
    def token(value,word=None):
        k,a,b=aggregate.row(value,3)
        require(all(type(x)is int for x in value)and k==1 and 0<=a<b<=len(source),'invalid tagged token')
        text=source[a:b].decode('ascii');require(word is None or text==word,'wrong tagged keyword')
        return text
    def owner(i):
        require(type(i)is int and 0<=i<len(raw[2])and raw[2][i][0]==2,'tag syntax has no nominal owner')
    invariants=[];roots=[]
    for row in raw[14]:
        i,keyword,root=aggregate.row(row,3);owner(i);token(keyword,'invariant');roots.append(root)
        invariants.append(dict(aggregate=i,byte_offset=keyword[1]))
    if any(raw[i]for i in (5,6,7)):
        resources=resource.read_tree([3,*raw[1:9]],source,expression_roots=roots,match_syntax=match_syntax);base=resources.pop('base')
    else:
        require(raw[8]==[],'orphan capabilities')
        base=aggregate.read_tree([2,*raw[1:5]],source,expression_roots=roots,match_syntax=match_syntax)
        resources=dict(concepts=[],externals=[],type_uses=[])
    predicates=base.pop('extra_expressions')
    nodes={row[0]:row[1:]for row in raw[1][4]}
    def predicate_tokens(root):
        todo=[root];tokens=[]
        while todo:
            kind,integer,t,left,right,args=nodes[todo.pop()];tokens.append(t)
            if kind==3:todo.extend((left,right))
            elif kind==4:todo.append(left);todo.extend(raw[1][5][args[0]:sum(args)])
            elif kind==5:todo.extend(row[1]for row in raw[4][args[0]:sum(args)])
            elif kind in(6,7):todo.append(left)
        return sorted(tokens,key=lambda t:t[1])
    for i,(root,predicate)in enumerate(zip(roots,predicates)):
        invariants[i].update(predicate=predicate,tokens=predicate_tokens(root))
    tables=[];used=set()
    for row in raw[15]:
        i,visibility,keyword,span=aggregate.row(row,4);owner(i);token(visibility,'pub');token(keyword,'match')
        start,count=aggregate.row(span,2)
        require(type(start)is int and type(count)is int and 0<=start<=start+count<=len(raw[16]),'invalid public table range')
        entries=[]
        for j in range(start,start+count):
            require(j not in used,'shared match entry');used.add(j);name,field=aggregate.row(raw[16][j],2)
            entries.append(dict(name=token(name),field=token(field),name_byte_offset=name[1],field_byte_offset=field[1]))
        tables.append(dict(aggregate=i,visibility_byte_offset=visibility[1],keyword_byte_offset=keyword[1],entries=entries))
    require(len(used)==len(raw[16]),'unclaimed match entries')
    return dict(base=base,resources=resources,ownership=raw[9:14],invariants=invariants,match_tables=tables)

def legacy_probes():
    rows=protocol.decode(FIXTURES.read_text(encoding='utf8'))['legacy_probes']
    aggregate.require([c['id']for c in rows]==['legacy-scalar-format','legacy-prefix-and-call','legacy-control-flow'],'missing legacy AST controls')
    return rows

def check_tree(raw,source,expected):
    aggregate.require(protocol.exact(read_tree(raw,source),expected),'tagged AST differs from independent tree and source tokens')

def negative_controls(raw,source,expected):
    mutations=[]
    def add(name,fn):
        bad=copy.deepcopy(raw);fn(bad);mutations.append((name,bad))
    add('erased-version-five',lambda r:r.__setitem__(0,4))
    add('wrong-invariant-owner',lambda r:r[14][0].__setitem__(0,0))
    add('boolean-invariant-owner',lambda r:r[14][0].__setitem__(0,True))
    add('wrong-keyword-occurrence',lambda r:r[14][0].__setitem__(1,r[15][0][2]))
    add('missing-predicate',lambda r:r[14].clear())
    add('duplicate-predicate-root',lambda r:r[14].append(copy.deepcopy(r[14][0])))
    add('wrong-table-owner',lambda r:r[15][0].__setitem__(0,999))
    add('wrong-visibility-token',lambda r:r[15][0].__setitem__(1,r[15][0][2]))
    add('foreign-entry-range',lambda r:r[15][0][3].__setitem__(0,999))
    add('boolean-range-count',lambda r:r[15][0][3].__setitem__(1,True))
    add('unclaimed-entry',lambda r:r[16].append(copy.deepcopy(r[16][0])))
    add('wrong-public-name-token',lambda r:r[16][0].__setitem__(0,r[16][1][0]))
    add('wrong-payload-field-token',lambda r:r[16][0].__setitem__(1,r[16][1][1]))
    add('floating-expression-kind',lambda r:r[1][4][0].__setitem__(1,float(r[1][4][0][1])))
    names=[row for row in raw[1][4]if row[1]==2 and source[row[3][1]:row[3][2]]==b'self']
    if len(names)>1:
        identity=names[0][0];replacement=copy.deepcopy(names[1][3])
        add('identical-name-from-other-occurrence',lambda r:next(row for row in r[1][4]if row[0]==identity).__setitem__(3,replacement))
    for name,bad in mutations:
        try:check_tree(bad,source,expected)
        except(ValueError,KeyError,IndexError,TypeError):continue
        raise ValueError('corrupt finite tag AST accepted: '+name)
    return [name for name,_ in mutations]

def accept(recorder,compiler,cc,result):
    result.update(status='incomplete',tagged_syntax_verified=False,finite_tag_proofs_verified=False,
        public_match_semantics_verified=False,user_codegen_verified=False,cases=[],legacy_probes=[],semantic_guards=[],negative_controls=[],reference_decisions=[])
    result['manifest_sha256']=digest(FIXTURES)
    root=recorder.directory/'tagged-parser';root.mkdir();isolated=root/'standalone';isolated.mkdir()
    def build(name,manifest):
        target=root/(name+('.exe'if os.name=='nt'else''));recorder.run([compiler,'build',manifest,'-o',target,'--cc',cc, *QUERY_BUILD]);copied=isolated/target.name;shutil.copy2(target,copied)
        result.setdefault('emitters',[]).append(dict(name=name,c_sha256=digest(target.with_suffix('.c')),binary_sha256=digest(copied)))
        return copied
    parser=build('parser',COMPILER_MANIFEST)
    for case in fixtures():
        folder=root/case['id'];folder.mkdir();source=folder/'source.cappu';source.write_bytes(case['source'].encode());error=case['expected'].get('diagnostic');outputs=[]
        for mode in('vm','native'):
            target=folder/(mode+'.json');command=[compiler,'run',COMPILER_MANIFEST]if mode=='vm'else[parser]
            out=recorder.run([*command,'--input',source,'--output',target,'--fuel','50000000'],expected=13 if error else 0,cwd=isolated,env={**os.environ,'PATH':''}if mode=='native'else None)
            verify_c11.check_driver(case['id'],out,3 if error else 0,error['code']if error else 0,position(source.read_bytes(),error['byte_offset'])if error else None)
            aggregate.require(target.exists()is(error is None),'wrong tagged AST presence')
            if not error:
                raw=protocol.decode(target.read_text(encoding='utf8'));check_tree(raw,source.read_bytes(),case['expected']);outputs.append(target.read_bytes())
                if case['id']=='C1950'and mode=='native':result['negative_controls']=negative_controls(raw,source.read_bytes(),case['expected'])
        if not error:aggregate.require(outputs[0]==outputs[1],'VM/native tagged syntax differs')
        recorder.run([compiler,'check',source],expected=case['seed_exit'],kind='reference_decision_mismatch')
        row=dict(id=case['id'],status='passed',source_sha256=digest(source))
        if not error:row['output_sha256']=digest(folder/'native.json')
        result['cases'].append(row);result['reference_decisions'].append(dict(id=case['id'],exit=case['seed_exit'],scope='source decision only; finite relation not validated by F0'))
    for case in legacy_probes():
        folder=root/case['id'];folder.mkdir();source=folder/'source.cappu';source.write_bytes(case['source'].encode());outputs=[]
        for mode in('vm','native'):
            target=folder/(mode+'.json');command=[compiler,'run',COMPILER_MANIFEST]if mode=='vm'else[parser]
            out=recorder.run([*command,'--input',source,'--output',target,'--fuel','50000000'],cwd=isolated,env={**os.environ,'PATH':''}if mode=='native'else None)
            verify_c11.check_driver(case['id'],out,0,0,None);raw=protocol.decode(target.read_text(encoding='utf8'))
            if case['format']==1:
                aggregate.row(raw,6);raw=[2,raw,[],[],[]]
            else:aggregate.require(type(raw[0])is int and raw[0]==2,'legacy extended format changed')
            aggregate.require(protocol.exact(aggregate.read_tree(raw,source.read_bytes()),case['expected']),'legacy AST structure changed')
            outputs.append(target.read_bytes())
        aggregate.require(outputs[0]==outputs[1],'VM/native legacy AST differs')
        result['legacy_probes'].append(dict(id=case['id'],status='passed',source_sha256=digest(source),output_sha256=digest(folder/'native.json')))
    guard_folder=root/'guard-source';guard_folder.mkdir();(guard_folder/'main.cappu').write_text(union.guard_driver(),encoding='utf8')
    manifest=guard_folder/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n',encoding='utf8')
    guard=build('guard',manifest)
    for case in fixtures()[:19]:
        source=root/case['id']/'source.cappu';expected=case['expected'];starts=[i['byte_offset']for i in expected['invariants']]+[t['visibility_byte_offset']for t in expected['match_tables']];at=min(starts)
        value=case['guards']
        for mode in('vm','native'):
            command=[compiler,'run',manifest]if mode=='vm'else[guard]
            out=recorder.run([*command,'--input',source,'--fuel','50000000'],cwd=isolated,env={**os.environ,'PATH':''}if mode=='native'else None)
            aggregate.require(protocol.exact(protocol.decode(out),protocol.returned(value)),'finite tag declaration / body boundary mismatch')
        result['semantic_guards'].append(dict(id=case['id'],status='passed',ordinary=value['ordinary'],signature=value['signature'],checked=value['checked']))
    for name,driver in(('scalar',verify_c11.DRIVER),('aggregate',verify_aggregate_c11.DRIVER)):
        emitter=build(name,driver)
        for case in fixtures()[:19]:
            source=root/case['id']/'source.cappu';e=case['expected'];at=min([i['byte_offset']for i in e['invariants']]+[t['visibility_byte_offset']for t in e['match_tables']])
            for mode in('vm','native'):
                target=root/(case['id']+'-'+name+'-'+mode+'.c');command=[compiler,'run',driver]if mode=='vm'else[emitter]
                out=recorder.run([*command,'--input',source,'--output',target,'--fuel','50000000'],expected=13,cwd=isolated,env={**os.environ,'PATH':''}if mode=='native'else None)
                verify_c11.check_driver(case['id'],out,3,74,position(source.read_bytes(),at));aggregate.require(not target.exists(),'unproved finite tags emitted user C')
    result.update(status='passed',tagged_syntax_verified=True)

def main(argv=None):
    import verify
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--cappu',required=True,type=Path);parser.add_argument('--cc');parser.add_argument('--output',type=Path);parser.add_argument('--timeout',type=float,default=600);args=parser.parse_args(argv)
    if args.timeout<=0:parser.error('--timeout must be positive')
    def run(ctx):
        compiler=args.cappu.resolve()
        if not compiler.is_file():raise verify.Failure('tool_missing','Stage 0 executable missing',incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler),tagged_parser_manifest_sha256=digest(FIXTURES),tagged_parser={});accept(ctx.recorder,compiler,ctx.cc,ctx.report['tagged_parser'])
    previous=os.environ.get('CC')
    try:
        if args.cc is not None:os.environ['CC']=args.cc
        directory=(args.output or ROOT/'build/tagged-parser'/uuid.uuid4().hex).resolve();report=verify.run_gates(directory,args.timeout,gates=(verify.Gate('tagged-parser',run,tools=('cc',)),),complete_acceptance=False)
    finally:
        if previous is None:os.environ.pop('CC',None)
        else:os.environ['CC']=previous
    print('Finite tag syntax',report['status'],'(not finite relation or match semantics)');return {'passed':0,'failed':1,'incomplete':2}[report['status']]

if __name__=='__main__':raise SystemExit(main())

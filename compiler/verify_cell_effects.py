"""Verify checked storage effects at original semantic publication sites."""
import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from compiler import verify_cleanup_ir as transport
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST,digest,QUERY_BUILD

FIXTURES=ROOT/'compiler/fixtures/resource-cleanup/cell-effects.json'
CAP=512

def require(test,message):
    if not test:raise ValueError(message)

def fixtures():
    data=protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(data.get('schema')==1 and data.get('component')=='cell-effects'
            and data.get('scope')=='checked-owned-storage-effects-not-executable-ir','wrong effect scope')
    cases=data['cases']
    require([c['id'] for c in cases]==[f'C{i}' for i in range(4100,4119)],'missing cell-effect priors')
    require(len({c['name'] for c in cases})==len(cases),'duplicate cell-effect name')
    for c in cases:
        require(isinstance(c['source'],str),'incomplete source prior')
        if 'unsupported' in c:
            require(not c['queries'] and isinstance(c['planned_events'],list)
                    and c['source_runtime'].startswith('not-supported-by-Stage0'),'incomplete unsupported prior')
            require(c['unsupported']['phase']==2 and c['unsupported']['code']==10,'wrong unsupported gate')
        else:
            require(c['queries'],'incomplete source prior')
            if 'planned_events' in c:
                require('events' not in c and isinstance(c['planned_events'],list)
                        and c['source_runtime'].startswith('not-supported-by-Stage0'),'planned runtime is not execution evidence')
            else:require(isinstance(c['events'],list),'incomplete source prior')
        for query in c['queries']:
            require(query['site']['kind'] in {'entry','value','boundary','case'},'wrong publication site')
            require(all(e['kind'] in {'init','move'} for e in query['effects']),'wrong effect operation')
    return cases

def driver():
    # Reuse the established input/return transport, not its cleanup oracle.
    with patch.object(transport,'CAP',CAP):text=transport.driver()
    start=text.index('fn dump(c:&clean::Cleanup,rows:&mut Vec<Row>)->bool{')
    end=text.index('fn u32_at(',start)
    dump='''fn group(c:&clean::Cleanup,rows:&mut Vec<Row>,kind:usize,id:usize,f:usize,at:usize,b:usize,g:parser::Range)->bool{
 return add(rows,row(1,kind,id,f,at,b,g.start,g.count,0,0));
}
fn dump(c:&clean::Cleanup,rows:&mut Vec<Row>)->bool{
 let p=&c.program.checked;let mut f=0usize;
 while f<r::function_count(p){let sig=r::signature(p,f);let mut d=0usize;if r::destructor_entry(p,f){d=1;}
  if !add(rows,row(5,f,sig.name.start,sig.name.end,d,0,0,0,0,0))||!group(c,rows,1,f,f,sig.name.start,0,r::entry_effects(p,f)){return false;}
  let cells=r::function_cells(p,f);let mut i=0usize;while i<cells.count{let id=cells.start+i;if !add(rows,named(c,3,id,id,f)){return false;}i=i+1;}
  f=f+1;}
 let mut v=0usize;while v<r::value_count(p){let x=r::value(p,v);let n=r::node(p,v);
  if !group(c,rows,2,v,x.function,n.start,0,r::value_effects(p,v)){return false;}v=v+1;}
 let mut b=0usize;while b<r::boundary_count(p){let x=r::anchor(p,b);
  if !group(c,rows,3,b,x.function,x.at,x.kind as usize,r::boundary_effects(p,b,false))
   ||!group(c,rows,4,b,x.function,x.at,x.kind as usize,r::boundary_effects(p,b,true)){return false;}b=b+1;}
 let mut m=0usize;while m<r::match_case_count(p){let x=r::match_case(p,m);let arm=r::match_arm(p,x.arm);let f=r::scope(p,arm.scope).function;
  if !group(c,rows,5,m,f,r::match_arm_syntax(p,x.arm).pattern.start,0,r::case_effects(p,m,false))
   ||!group(c,rows,6,m,f,r::match_arm_syntax(p,x.arm).pattern.start,0,r::case_effects(p,m,true)){return false;}m=m+1;}
 let mut i=0usize;while i<r::effect_count(p){let e=r::effect(p,i);let cell=r::cell(p,e.cell);
  if r::type_info(p,cell.type_id).copyable{return false;}
  if !add(rows,row(2,i,e.cell,e.kind as usize,0,0,0,0,0,0)){return false;}i=i+1;}
 i=0;while i<r::field_count(p){let fd=r::field(p,i);if !add(rows,row(4,i+1,fd.name.start,fd.name.end,0,0,0,0,0,0)){return false;}i=i+1;}
 return vec_len(rows)<=CAPACITY;
}
'''.replace('CAPACITY',str(CAP))
    text=text[:start]+dump+text[end:]
    text=text.replace('import compiler::source as text;','import compiler::source as text;import compiler::parser as parser;')
    text=text.replace('&clean::Cleanup','&r::Checked').replace('&c.program.checked','c')
    text=text.replace('clean::analyze(source,64,&grants)','r::analyze(source,64,&grants)')
    text=text.replace('else if place.kind==3{s=r::node(c,place.root).start;e=s;}',
                      'else if place.kind==3{s=r::node(c,place.root).start;e=s;}else if place.kind==4||place.kind==5{s=place.root;e=s;}')
    return text

def offset(source,where):
    needle=where['text'].encode();at=-1
    for _ in range(where.get('occurrence',0)+1):
        at=source.find(needle,at+1)
        require(at>=0,f'query source anchor missing: {where}')
    return at+where.get('offset',0)

def decode(source,value):
    require(type(value) is dict and set(value)=={'phase','code','at','count',*(f'r{i}' for i in range(CAP))},'wrong effect observation keys')
    require(all(type(value[k]) is int and value[k]>=0 for k in ['phase','code','at','count']),'wrong output counts')
    require(value['phase']==value['code']==0,f'query failed: {value["phase"]}/{value["code"]}@{value["at"]}')
    require(0<value['count']<=CAP,'effect observation capacity exceeded')
    rows=[]
    for i in range(CAP):
        row=value[f'r{i}'];require(type(row) is dict and set(row)==set('abcdefghij')
             and all(type(v) is int and v>=0 for v in row.values()),'bad effect observation row')
        if i>=value['count']:require(not any(row.values()),'nonzero effect padding')
        else:rows.append(row)
    raw=source.encode('utf8');names={};fields={};cells={};effects={};sites=[]
    for row in rows:
        a=row['a']
        if a==5:
            require(row['b'] not in names,'duplicate function row')
            names[row['b']]='drop' if row['e'] else raw[row['c']:row['d']].decode()
        elif a==4:
            require(row['b'] not in fields,'duplicate field row')
            fields[row['b']]=raw[row['c']:row['d']].decode()
        elif a==3:
            require(row['b'] not in cells,'duplicate physical cell row');cells[row['b']]=row
        elif a==2:
            require(row['b'] not in effects and row['d'] in {1,2},'duplicate or invalid effect');effects[row['b']]=row
        elif a==1:sites.append(row)
        else:raise ValueError('unknown effect observation tag')
    require(set(cells)==set(range(len(cells))) and set(effects)==set(range(len(effects))),'missing cell/effect rows')
    decoded_cells={}
    for i,row in cells.items():
        require(row['d'] in {1,2,3,4,5} and row['c']<=3 and row['j'] in names,'bad cell identity')
        kind={1:'parameter',2:'local',3:'temporary',4:'payload',5:'match-input'}[row['d']]
        cell=dict(kind=kind,function=names[row['j']],path=[fields[v] for v in [row['g'],row['h'],row['i']][:row['c']]])
        if kind=='temporary':cell['at']=row['e']
        elif kind in {'payload','match-input'}:cell['index']=row['e']
        else:cell['name']=raw[row['e']:row['f']].decode()
        decoded_cells[i]=cell
    result=[];used=[];seen=set()
    for site in sites:
        require(site['b'] in range(1,7) and (site['b'],site['c']) not in seen,'duplicate effect site')
        seen.add((site['b'],site['c']))
        events=[]
        for i in range(site['g'],site['g']+site['h']):
            require(i in effects and effects[i]['c'] in decoded_cells,'effect refers outside owner')
            e=effects[i];cell=decoded_cells[e['c']]
            require(names.get(site['d'])==cell['function'],'effect crosses function owner')
            events.append(dict(kind={1:'init',2:'move'}[e['d']],cell=cell));used.append(i)
        result.append(dict(kind=site['b'],id=site['c'],function=names.get(site['d']),at=site['e'],boundary=site['f'],effects=events))
    require(sorted(used)==list(range(len(effects))),'effect ranges do not partition the arena')
    return dict(sites=result,cells=decoded_cells,effect_count=len(effects))

def decode_rejection(case,value):
    require(type(value) is dict and set(value)=={'phase','code','at','count',*(f'r{i}' for i in range(CAP))},'wrong rejected observation keys')
    require(all(type(value[k]) is int and value[k]>=0 for k in ['phase','code','at','count']),'wrong rejected observation counts')
    expected=case['unsupported']
    require((value['phase'],value['code'],value['at'],value['count'])
            ==(expected['phase'],expected['code'],offset(case['source'].encode(),expected['at']),0),'wrong rejection or published owner')
    for i in range(CAP):
        row=value[f'r{i}']
        require(type(row) is dict and set(row)==set('abcdefghij')
                and all(type(v) is int and v==0 for v in row.values()),'rejected query published rows')


def expected_cell(source,spec,function):
    result=dict(kind=spec['kind'],function=spec.get('function',function),path=spec.get('path',[]))
    if 'at' in spec:result['at']=offset(source,spec['at'])
    elif 'index' in spec:result['index']=spec['index']
    else:result['name']=spec['name']
    return result

def compare(case,observed):
    raw=case['source'].encode();checked=[]
    for query in case['queries']:
        site=query['site'];kind={'entry':1,'value':2,'boundary':4 if site.get('when')=='after' else 3,'case':6 if site.get('when')=='after' else 5}[site['kind']]
        candidates=[s for s in observed['sites'] if s['kind']==kind]
        if site['kind']=='entry':candidates=[s for s in candidates if s['function']==site['function']]
        else:
            at=offset(raw,site['at']);candidates=[s for s in candidates if s['at']==at]
            if site['kind']=='boundary':candidates=[s for s in candidates if s['boundary']==site['boundary']]
            if 'id' in site:candidates=[s for s in candidates if s['id']==site['id']]
        require(len(candidates)==1,f'{case["id"]}: ambiguous/missing effect site {site}: {candidates}')
        actual=candidates[0]['effects'];function=candidates[0]['function']
        if 'project_cells' in query:
            cells=[expected_cell(raw,c,function) for c in query['project_cells']]
            actual=[e for e in actual if e['cell'] in cells]
        expected=[dict(kind=e['kind'],cell=expected_cell(raw,e['cell'],function)) for e in query['effects']]
        require(actual==expected,f'{case["id"]}: {site}: expected {expected}, got {actual}')
        checked.append(candidates[0])
    return checked

def mutation_controls(case,observed):
    selected=compare(case,observed);count=0
    for query,site in zip(case['queries'],selected):
        bad=copy.deepcopy(observed)
        target=next(s for s in bad['sites'] if (s['kind'],s['id'])==(site['kind'],site['id']))
        if query['effects']:
            first=query['effects'][0]
            wanted=dict(kind=first['kind'],cell=expected_cell(case['source'].encode(),first['cell'],site['function']))
            hit=next(e for e in target['effects'] if e==wanted)
            hit['kind']='move' if hit['kind']=='init' else 'init'
        else:
            event=next(e for s in observed['sites'] for e in s['effects'])
            event=copy.deepcopy(event)
            if 'project_cells' in query:
                # The injected error must stay inside the oracle's selected
                # cells; an unrelated cell is deliberately filtered out.
                event['cell']=expected_cell(case['source'].encode(),query['project_cells'][0],site['function'])
            target['effects'].append(event)
        try:compare(case,bad)
        except ValueError:count+=1
        else:raise ValueError(case['id']+' comparator swallowed an effect mutation')
    return count

def accept(recorder,compiler,cc,result,*,name='cell-effects',cases=None,query=None):
    root=recorder.directory/name;root.mkdir()
    (root/'main.cappu').write_text(driver() if query is None else query,encoding='utf8')
    manifest=root/'cappu.toml';manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n')
    binary=root/('query.exe' if os.name=='nt' else 'query')
    recorder.run([compiler,'build',manifest,'-o',binary,'--cc',cc,*QUERY_BUILD])
    standalone=root/'standalone';standalone.mkdir();copied=standalone/binary.name;shutil.copy2(binary,copied)
    result.update(status='incomplete',cases=[],query_sha256=digest(copied),mutation_controls=0)
    for case in fixtures() if cases is None else cases:
        folder=root/case['id'];folder.mkdir();payload=folder/'input.bin';payload.write_bytes(transport.encode(case['source']))
        values=[]
        for mode in ['vm','native']:
            command=[compiler,'run',manifest] if mode=='vm' else [copied]
            text=recorder.run([*command,'--input',payload,'--fuel','200000000'],cwd=standalone,
                             env={**os.environ,'PATH':''} if mode=='native' else None)
            output=protocol.decode(text);require(output['status']=='returned',case['id']+' query did not return');values.append(output['value'])
        require(protocol.exact(*values),case['id']+' raw VM/native effect rows differ')
        if 'unsupported' in case:
            decode_rejection(case,values[0])
            result['cases'].append(dict(id=case['id'],status='passed',source_sha256=digest(payload),
                checked_rejection=case['unsupported'],effect_count=0,source_runtime=case['source_runtime']))
            continue
        observed=decode(case['source'],values[0]);compare(case,observed)
        result['mutation_controls']+=mutation_controls(case,observed)
        record=dict(id=case['id'],status='passed',source_sha256=digest(payload),effect_count=observed['effect_count'])
        if 'source_runtime' in case:record['source_runtime']=case['source_runtime']
        result['cases'].append(record)
    result['status']='passed'

def main(argv=None):
    import verify
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    def run(ctx):
        ctx.report['cell_effects']={};accept(ctx.recorder,args.cappu.resolve(),ctx.cc,ctx.report['cell_effects'])
    report=verify.run_gates(args.output.resolve(),gates=(verify.Gate('cell-effects',run,tools=('cc',)),),complete_acceptance=False)
    print('cell-effects '+report['status'])
    return {'passed':0,'failed':1,'incomplete':2}[report['status']]

if __name__=='__main__':raise SystemExit(main())

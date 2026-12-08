"""Read-only audit of the atomic match-semicolon fixture migration.

Run against the pre-migration revision with a Stage 0 binary providing the old
statement locator. Packed tables label byte positions explicitly: other numbers
remain type/capability identities, tag values, counts and initialization states.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from tools.migrate_match_semicolons import insert,locate,shift

FILES=['named-match-types','named-match-storage','named-match-moves',
       'named-match-capabilities','named-match-cleanup-views',
       'match-evaluation-input','named-match-parser','cases']
# Reviewed F0-only statement forms that the old Stage 0 grammar cannot locate.
TERMINAL={'C3315','C3104','C3115','C3004','C3016','C2904','C2917','C2926','C2933'}


def shift_packed(name,e,ends,source,newsource,logs,case_id,filename):
    def moved(v):
        assert type(v) is int
        return v+sum(end<=v for end in ends)
    def cols(row,indices,path):
        for i in indices:
            before=row[i];after=moved(before);row[i]=after
            if before!=after:
                assert source.encode()[before:before+1]==newsource.encode()[after:after+1],(case_id,path,i)
                logs.append(dict(file=filename,id=case_id,path=path+'/'+str(i),old=before,new=after))
    def path_values(values,path):
        cols(values,range(len(values)),path)
    def table_rows(d,key,columns):
        for i,row in enumerate(d.get(key,[])):cols(row,columns,key+'/'+str(i))
    if name=='named-match-types' and 'data' in e:
        d=e['data']
        for key,columns in [('matches',[0,1,3,4]),('arms',[0,1,2]),('payloads',[0,1]),('reads',[0,1]),('locals',[0]),('projections',[0])]:table_rows(d,key,columns)
        for i,row in enumerate(d['projections']):path_values(row[2],'projections/'+str(i)+'/2')
    elif name=='named-match-storage' and 'matches' in e:
        for key,columns in [('matches',[0,1,3,5,7,8]),('arms',[0,1,2,4]),('reads',[0,1,3])]:table_rows(e,key,columns)
        for key,column in [('matches',6),('arms',3),('arms',6),('reads',4)]:
            for i,row in enumerate(e[key]):path_values(row[column],key+'/'+str(i)+'/'+str(column))
    elif name=='named-match-moves' and 'data' in e:
        d=e['data']
        for key,columns in [('matches',[0]),('arms',[0]),('cases',[0,1,2])]:table_rows(d,key,columns)
    elif name=='named-match-capabilities' and 'bindings' in e:
        for i,row in enumerate(e['bindings']):
            cols(row,[0],'bindings/'+str(i))
            for j,slot in enumerate(row[1]):path_values(slot[0],'bindings/'+str(i)+'/1/'+str(j)+'/0')
        table_rows(e,'calls',[0])
        if 'plan' in e:cols(e['plan'],[2],'plan')
    elif name=='named-match-cleanup-views':
        for i,row in enumerate(e):
            cols(row,[0,1],str(i))
            for col in [10,11,13]:
                for j,path in enumerate(row[col]):cols(path,[0],str(i)+'/'+str(col)+'/'+str(j))
    elif name=='match-evaluation-input':
        table_rows(e,'matches',[0,1]);table_rows(e,'arms',[0,1])
        for i,row in enumerate(e['matches']):
            for col in [4,5]:path_values(row[col],'matches/'+str(i)+'/'+str(col))
            for j,case in enumerate(row[6]):cols(case,[2,3],'matches/'+str(i)+'/6/'+str(j))
    return e


def audit(base,cappu):
    rows=[];packed=[]
    for name in FILES:
        relative='compiler/fixtures/variants/'+name+'.json'
        old=json.loads(subprocess.check_output(['git','show',base+':'+relative],cwd=ROOT))
        current=json.loads((ROOT/relative).read_text(encoding='utf8'))
        indexed={c['id']:c for c in current['cases']}
        for before in old['cases']:
            after=indexed[before['id']];source=before['source']
            ends=locate(cappu,source) if 'match' in source else []
            reason='old statement grammar' if ends is not None else 'unchanged F0-only / intentional rejected input'
            if before['id'] in TERMINAL:
                assert source.endswith('}}');ends=[len(source.encode())-1]
                reason='reviewed F0 statement: final match before function close'
            if before['id']=='C2806':
                assert before['expected']['functions'][0]['body'][0]['expression']['arms'][0]['result']['keyword_byte_offset']==31
                ends=[86];reason='retain the frozen F0 arm tail; only outer statement terminates'
            if before['id']=='C2912':
                assert before['expected']=={'error':{'phase':2,'code':10,'byte_offset':415}}
                ends=[490];reason='preserve the existing unsupported F0 result-tail case; only outer statement terminates'
            ends=ends or [];wanted=insert(source,ends)
            if wanted!=after['source']:raise ValueError(before['id']+': unreviewed source rewrite')
            if 'source_sha256' in after and after['source_sha256']!=hashlib.sha256(wanted.encode()).hexdigest():
                raise ValueError(before['id']+': stale source hash')
            for key,value in before.items():
                if key in {'source','source_sha256'}:continue
                dictionary_log=[];expected=shift(copy.deepcopy(value),ends,dictionary_log,[])
                if key=='expected':expected=shift_packed(name,expected,ends,source,wanted,packed,before['id'],relative)
                if after[key]!=expected:raise ValueError(before['id']+': changed oracle / metadata '+key)
            rows.append(dict(file=relative,id=before['id'],insertions=ends,reason=reason))
    return dict(status='passed',scope='source and preexisting fixture-oracle migration only',
                base=base,read_only=True,cases=rows,packed_byte_position_shifts=packed)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base',required=True);p.add_argument('--cappu',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path);a=p.parse_args(argv)
    result=audit(a.base,a.cappu.resolve());a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
    print('Match migration audit passed:',len(result['cases']),'old cases; source, byte columns and non-position values checked')
    return 0


if __name__=='__main__':raise SystemExit(main())

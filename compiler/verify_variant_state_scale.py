"""Function-local union state rows, through the actual Checked factory."""
import argparse
import copy
import hashlib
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
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD
from compiler.verify_resource_storage import scalar_paths

FUEL = 2000000000
HASHES = ('b38589ff78f2cb47e040c8cf9017b54877715c6b24cd12e583ea40c8f87759b1',
          'f931abb3b79fc1f0bf09253323c2fce8be5d45ae8973478a92b476afe0983157',
          'e9a8ae21b27fdb04924636cbb9e9b2251f0c59d5a1f45ef4eb38d2738c8eae0c')


def fixtures():
    rows = []
    for count, sha in zip((1, 120, 300), HASHES):
        source = 'type U = union {x:i32,y:i32};\n' + '\n'.join(f'fn f{i}(u:U)->i32{{return 0;}}' for i in range(count)) + '\nfn main(){}\n'
        if hashlib.sha256(source.encode()).hexdigest() != sha:
            raise ValueError('frozen union scale source changed')
        rows.append(dict(id=f'union-functions-{count}', source=source, count=count, source_sha256=sha))
    return rows


def snapshot(function):
    return dict(start=4*function, count=4, width=7, initialized=2, present=2, selected=2, mask=3, foreign=True)


def expected_value(case):
    count = case['count']
    return dict(error={'None': True}, functions=count+1, cells=4*count, boundaries=2*count+1,
                states=8*count, extra_states=14*count, unions=count, members=2*count,
                first=snapshot(0), middle=snapshot(count//2), last=snapshot(count-1),
                empty=dict(start=4*count, count=0, width=0))


def check(case, raw):
    protocol.require_equal(case, protocol.decode(raw), protocol.returned(expected_value(case)), 'function_union_state_mismatch')


def driver():
    return '''import compiler::resource_flow as r;import compiler::source as text;
type Snapshot = {start:usize,count:usize,width:usize,initialized:u8,present:u8,selected:u8,mask:usize,foreign:bool};
type Empty = {start:usize,count:usize,width:usize};
type Output = {error:Option<r::Diagnostic>,functions:usize,cells:usize,boundaries:usize,states:usize,extra_states:usize,unions:usize,members:usize,first:Snapshot,middle:Snapshot,last:Snapshot,empty:Empty};
fn empty()->Snapshot{return Snapshot{start:0,count:0,width:0,initialized:0,present:0,selected:0,mask:0,foreign:false};}
fn failure(e:r::Diagnostic)->Output{return Output{error:Some(e),functions:0,cells:0,boundaries:0,states:0,extra_states:0,unions:0,members:0,first:empty(),middle:empty(),last:empty(),empty:Empty{start:0,count:0,width:0}};}
fn observe(p:&r::Checked,f:usize)->Snapshot{
 let range=r::function_cells(p,f);let mut b=0usize;
 while b<r::boundary_count(p){let anchor=r::anchor(p,b);if anchor.function==f && anchor.kind==3{
  let mut initialized=0u8;match r::boundary_state(p,b,range.start){Some(flag)=>{initialized=flag;},None=>{return empty();},};
  let mut mask=0usize;if r::member_possible(p,b,f,0){mask=1;}if r::member_possible(p,b,f,1){mask=mask+2;}
  let mut other=0usize;if f==0{other=1;}let foreign_cell=r::function_cells(p,other).start;let mut foreign=false;
  match r::boundary_state(p,b,foreign_cell){None=>{foreign=r::presence_at(p,b,foreign_cell)==0 && r::selection_at(p,b,other)==0 && !r::member_possible(p,b,other,0);},Some(_)=>{},};
  return Snapshot{start:range.start,count:range.count,width:r::function_extra_width(p,f),initialized:initialized,present:r::presence_at(p,b,range.start),selected:r::selection_at(p,b,f),mask:mask,foreign:foreign};
 }b=b+1;}return empty();
}
fn main()->Output{
 let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(r::Diagnostic{phase:255,code:status,position:text::Position{byte_offset:0,line:1,column:1}});}
 match text::from_bytes(raw){Err(pos)=>{return failure(r::Diagnostic{phase:255,code:254,position:pos});},Ok(source)=>{
  let grants=vec_new::<r::Grant>();match r::analyze(source,64,&grants){Err(e)=>{return failure(e);},Ok(p)=>{
   let count=r::function_count(&p)-1;let mut members=0usize;let mut i=0usize;while i<r::union_count(&p){members=members+r::union_info(&p,i).members.count;i=i+1;}
   let last=r::function_cells(&p,count);
   return Output{error:None,functions:r::function_count(&p),cells:r::cell_count(&p),boundaries:r::boundary_count(&p),states:r::state_count(&p),extra_states:r::extra_state_count(&p),unions:r::union_count(&p),members:members,first:observe(&p,0),middle:observe(&p,count/2),last:observe(&p,count-1),empty:Empty{start:last.start,count:last.count,width:r::function_extra_width(&p,count)}};
  },};
 },};
}'''


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', cleanup_verified=False, user_codegen_verified=False, cases=[], mutations=0, fuel=FUEL)
    root = recorder.directory / 'variant-state-scale'
    root.mkdir()
    project, standalone = root/'query', root/'standalone'
    project.mkdir()
    standalone.mkdir()
    (project/'main.cappu').write_text(driver(), encoding='utf-8', newline='\n')
    manifest = project/'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n', encoding='utf-8', newline='\n')
    target = project/('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD])
    copied = standalone/target.name
    shutil.copy2(target, copied)
    result['query'] = dict(c_sha256=digest(target.with_suffix('.c')), binary_sha256=digest(copied))
    for case in fixtures():
        folder = root/case['id']
        folder.mkdir()
        source = folder/'input.cappu'
        source.write_text(case['source'], encoding='utf-8', newline='\n')
        recorder.run([compiler, 'check', source], kind='decision_mismatch')
        outputs = []
        for mode, cmd in (('vm', [compiler, 'run', manifest]), ('native', [copied])):
            raw = recorder.run([*cmd, '--input', source, '--fuel', str(FUEL)], cwd=standalone,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            check(case, raw)
            outputs.append(protocol.decode(raw))
            (folder/(mode+'.json')).write_text(raw, encoding='utf-8', newline='\n')
        if not protocol.exact(*outputs):
            raise ValueError('VM/native union scale differs')
        for path, old in scalar_paths(expected_value(case)):
            bad = copy.deepcopy(expected_value(case))
            cursor = bad
            for key in path[:-1]: cursor = cursor[key]
            cursor[path[-1]] = not old if type(old) is bool else old+1
            try: check(case, json.dumps(protocol.returned(bad)))
            except ValueError: result['mutations'] += 1
            else: raise ValueError('union scale metadata mutation accepted')
        result['cases'].append(dict(id=case['id'], status='passed', input_sha256=digest(source), output_sha256=digest(folder/'native.json')))
    result['status'] = 'passed'


def main():
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', required=True, type=Path)
    parser.add_argument('--cc')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    def run(ctx):
        ctx.report['variant_state_scale'] = {}
        accept(ctx.recorder, args.cappu.resolve(), ctx.cc, ctx.report['variant_state_scale'])
    previous = os.environ.get('CC')
    try:
        if args.cc: os.environ['CC'] = args.cc
        directory = args.output or ROOT/'build/variant-state-scale'/uuid.uuid4().hex
        report = verify.run_gates(directory.resolve(), 600, gates=(verify.Gate('variant-state-scale', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None: os.environ.pop('CC', None)
        else: os.environ['CC'] = previous
    print('Function-local union states', report['status'])
    return {'passed':0, 'failed':1, 'incomplete':2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

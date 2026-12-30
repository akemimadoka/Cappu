"""Distinguish static union witnesses from runtime cleanup dispatch."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_resource_reference as reference
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/union-cleanup-witness.json'
NONE = {'None': True}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'union-cleanup-witness'
            and data.get('range') == 'C2700-C2799', 'wrong union witness manifest')
    require([c['id'] for c in data['cases']] == [f'C{i}' for i in [*range(2700, 2710), *range(2714, 2717)]]
            and [c['id'] for c in data['reference_cleanup']] == [f'C{i}' for i in range(2710, 2714)],
            'missing independent union witness cases')
    for case in [*data['cases'], *data['reference_cleanup']]:
        require(hashlib.sha256(case['source'].encode()).hexdigest() == case['source_sha256'],
                'frozen union witness Source changed')
    for case in data['cases']:
        q = case['query']
        require(set(q) == {'function', 'at', 'local'}
                and all(type(v) is int and 0 <= v < 2**32 for v in q.values())
                and q['at'] < len(case['source'].encode()), 'invalid union witness query')
    return data


def driver():
    return '''import compiler::resource_plan as plan;import compiler::resource_flow as r;
import compiler::source as text;import compiler::typed as typed;
type Snapshot = {found:bool,belongs:bool,reachable:bool,planned:bool,initialized:Option<u8>,
 presence:u8,selection:u8,candidates:usize,static_member:Option<usize>,whole_member_ready:bool};
type Output = {error:Option<typed::Diagnostic>,invalid:bool,snapshot:Snapshot};
fn empty()->Snapshot{return Snapshot{found:false,belongs:false,reachable:false,planned:false,
 initialized:None,presence:0,selection:0,candidates:0,static_member:None,whole_member_ready:false};}
fn failure(code:u8)->Output{return Output{error:Some(typed::Diagnostic{phase:255,code:code,
 position:text::Position{byte_offset:0,line:1,column:1}}),invalid:false,snapshot:empty()};}
fn u32_at(raw:&Vec<u8>,at:usize)->usize{return (vec_get_copy(raw,at) as usize)
 +(vec_get_copy(raw,at+1) as usize)*256+(vec_get_copy(raw,at+2) as usize)*65536
 +(vec_get_copy(raw,at+3) as usize)*16777216;}
fn invalid(p:&r::Checked)->bool{
 let max=18446744073709551615usize;
 match r::boundary_state(p,max,max){Some(_)=>{return false;},None=>{},};
 return r::presence_at(p,max,max)==0 && r::selection_at(p,max,max)==0
  && !r::member_possible(p,max,max,max);
}
fn observe(p:&r::Checked,raw:&Vec<u8>,boundary:&mut usize)->Snapshot{
 let function=u32_at(raw,0);let at=u32_at(raw,4);let local=u32_at(raw,8);
 let mut root:Option<usize>=None;let mut cell:Option<usize>=None;let mut fact:Option<usize>=None;
 let mut i=0usize;
 while i<r::member_root_count(p){let x=r::member_root(p,i);
  if x.kind==2 && x.index==local{root=Some(i);}i=i+1;}
 match root{None=>{return empty();},Some(root)=>{
  i=0;while i<r::union_count(p){let x=r::union_info(p,i);
   if x.root==root && x.path.count==0{fact=Some(i);}i=i+1;}
 }};
 i=0;while i<r::cell_count(p){let x=r::cell(p,i);match x.parent{None=>{
  let place=r::place_info(p,x.place);if place.kind==2 && place.root==local{cell=Some(i);}
 },Some(_)=>{},};i=i+1;}
 match cell{None=>{return empty();},Some(cell)=>{match fact{None=>{return empty();},Some(fact)=>{
  let count=r::union_info(p,fact).members.count;if count>8{return empty();}
  i=0;while i<r::boundary_count(p){let a=r::anchor(p,i);
   if a.function==function && a.kind==5 && a.at==at{
    let b=r::boundary(p,i);let initialized=r::boundary_state(p,i,cell);
    let mut belongs=false;let mut complete=false;match initialized{Some(flag)=>{belongs=true;complete=flag==2;},None=>{},};
    let presence=r::presence_at(p,i,cell);let selection=r::selection_at(p,i,fact);let mut mask=0usize;let mut bit=1usize;
    let mut candidates=0usize;let mut single:Option<usize>=None;let mut j=0usize;
    while j<count{if r::member_possible(p,i,fact,j){mask=mask+bit;candidates=candidates+1;single=Some(j);}j=j+1;bit=bit*2;}
    if !belongs || !b.reachable || selection!=2 || candidates!=1{single=None;}
    let mut ready=false;match single{Some(_)=>{ready=complete && presence==2;},None=>{},};
    *boundary=i;
    return Snapshot{found:true,belongs:belongs,reachable:b.reachable,planned:false,
     initialized:initialized,presence:presence,selection:selection,
     candidates:mask,static_member:single,whole_member_ready:ready};
   }i=i+1;
  }
 }};}};return empty();
}
fn main()->Output{
 let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(status);}
 if vec_len(&raw)<12{return failure(253);}let mut bytes=vec_new::<u8>();let mut i=12usize;
 while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){Some(_)=>{return failure(252);},None=>{},};i=i+1;}
 let grants=vec_new::<r::Grant>();match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(source)=>{
  match r::analyze(source,64,&grants){
   Err(e)=>{return failure(e.code);},
   Ok(p)=>{
    // Snapshot this owner before lowering consumes it. An opaque constructor
    // still has static move facts, but cannot produce an executable plan.
    let guarded=invalid(&p);let mut boundary=0usize;
    let mut snap=observe(&p,&raw,&mut boundary);
    match plan::lower(p){
     Err(e)=>{return Output{error:Some(e),invalid:guarded,snapshot:snap};},
     Ok(program)=>{
      if snap.found{
       match plan::boundary_action(&program,boundary){
        Some(index)=>{let a=plan::action(&program,index);
         snap.planned=a.kind==3 && a.index==boundary && a.function==u32_at(&raw,0) && a.byte_offset==u32_at(&raw,4);
        },None=>{},
       };
      }
      return Output{error:None,invalid:guarded,snapshot:snap};
     },
    };
   },
  };
 }};
}'''


def expected(case):
    error = NONE
    if 'plan_rejection_at' in case:
        at = case['plan_rejection_at']
        error = {'Some': dict(phase=10, code=10, position=position(case['source'].encode(), at))}
    return protocol.returned(dict(error=error, invalid=True, snapshot=case['expected']))


def check(case, output):
    actual = protocol.decode(output)
    protocol.require_equal(case, actual, expected(case), 'union_witness_mismatch')
    return actual


def reference_entry(folder):
    # Use ordinary module semantics. Field-less classes without a destructor,
    # invariant or public pattern remain an explicit Stage 0 reference boundary.
    entry = folder / 'cappu.toml'
    entry.write_text('[modules]\nmain="source.cappu"\n', encoding='utf-8', newline='\n')
    return entry


def accept(recorder, compiler, cc, result, *, directory='union-cleanup-witness'):
    data = fixtures()
    result.update(status='incomplete', static_witness_verified=False,
                  stage0_cleanup_reference_verified=False, f0_cleanup_verified=False,
                  f0_user_codegen_verified=False, cases=[], reference_cleanup=[], controls=[])
    root = recorder.directory / directory
    root.mkdir()
    project = root / 'consumer'
    project.mkdir()
    isolated = root / 'standalone'
    isolated.mkdir()
    manifest = project / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8', newline='\n')
    (project / 'main.cappu').write_text(driver(), encoding='utf-8', newline='\n')
    suffix = '.exe' if os.name == 'nt' else ''
    binary = project / ('consumer' + suffix)
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    copied = isolated / binary.name
    shutil.copy2(binary, copied)
    result['consumer'] = dict(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(copied))
    for case in data['cases']:
        folder = root / case['id']
        folder.mkdir()
        q = case['query']
        path = folder / 'input.bin'
        path.write_bytes(struct.pack('<III', q['function'], q['at'], q['local']) + case['source'].encode())
        source = folder / 'source.cappu'
        source.write_bytes(case['source'].encode())
        observed = []
        for mode, command in [('vm', [compiler, 'run', manifest]), ('native', [copied])]:
            raw = recorder.run([*command, '--input', path, '--fuel', str(case['fuel'])], cwd=isolated,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            (folder / (mode + '.json')).write_text(raw, encoding='utf-8', newline='\n')
            observed.append(check(case, raw))
        require(protocol.exact(*observed), 'VM/native union witness differs')
        # Mutate actual native observations, including opaque and partial states.
        for field in ('found', 'belongs', 'reachable', 'planned', 'initialized', 'presence',
                      'selection', 'candidates', 'static_member', 'whole_member_ready'):
            bad = copy.deepcopy(observed[1])
            value = bad['value']['snapshot'][field]
            if type(value) is bool:
                replacement = not value
            elif type(value) is int:
                replacement = value + 1
            else:
                replacement = {'Some': 0} if value == NONE else NONE
            bad['value']['snapshot'][field] = replacement
            try:
                check(case, json.dumps(bad))
            except ValueError:
                result['controls'].append(case['id'] + '-' + field)
            else:
                raise ValueError('accepted forged union witness ' + field)
        for field in ('presence', 'selection', 'candidates'):
            for value in (False, 0.0):
                bad = copy.deepcopy(observed[1])
                bad['value']['snapshot'][field] = value
                try:
                    check(case, json.dumps(bad))
                except ValueError:
                    result['controls'].append(case['id'] + '-' + field + '-' + repr(value))
                else:
                    raise ValueError('accepted noninteger union witness ' + field)
        if 'plan_rejection_at' in case:
            bad = copy.deepcopy(observed[1])
            bad['value']['error'] = NONE
            try:
                check(case, json.dumps(bad))
            except ValueError:
                result['controls'].append(case['id'] + '-missing-plan-diagnostic')
            else:
                raise ValueError('missing opaque constructor rejection')
        entry = reference_entry(folder)
        output = recorder.run([compiler, 'check', entry], expected=case['seed_exit'], kind='reference_decision_mismatch')
        if 'seed_diagnostics' in case:
            require(re.findall(r'error\[(E\d+)\]', output) == case['seed_diagnostics'], 'Stage 0 reference scope changed')
        result['cases'].append(dict(id=case['id'], status='passed', source_sha256=digest(source),
                                   reference_manifest_sha256=digest(entry), input_sha256=digest(path),
                                   output_sha256=digest(folder / 'native.json'), reference_exit=case['seed_exit'],
                                   plan_error=observed[1]['value']['error'],
                                   reference_scope=case.get('reference_scope', 'same source accepted in Stage 0 project')))
    for case in data['reference_cleanup']:
        folder = root / case['id']
        folder.mkdir()
        source = folder / 'source.cappu'
        source.write_bytes(case['source'].encode())
        entry = reference_entry(folder)
        binary = folder / ('program' + suffix)
        row = dict(id=case['id'], source_sha256=digest(source), reference_manifest_sha256=digest(entry),
                   scope='Stage 0 single-module project only')
        if case['expected']['status'] == 'unsupported':
            for command in ([compiler, 'check', entry], [compiler, 'build', entry, '-o', binary, '--cc', cc, *QUERY_BUILD]):
                reference.run_checked(recorder, case, command, expected=2)
            require(not binary.exists() and not binary.with_suffix('.c').exists(), 'unsupported bare union emitted an artifact')
        else:
            code = 3 if case['expected']['status'] == 'trapped' else 0
            reference.run_checked(recorder, case, [compiler, 'run', entry], expected=code)
            recorder.run([compiler, 'build', entry, '-o', binary, '--cc', cc, *QUERY_BUILD])
            copied = isolated / (case['id'] + suffix)
            shutil.copy2(binary, copied)
            reference.run_checked(recorder, case, [copied], expected=code, cwd=isolated,
                                  env={**os.environ, 'PATH': ''})
            row.update(c_sha256=digest(binary.with_suffix('.c')), binary_sha256=digest(copied))
        row['status'] = 'passed'
        result['reference_cleanup'].append(row)
    result.update(status='passed', static_witness_verified=True, stage0_cleanup_reference_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--cc')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), union_witness_manifest_sha256=digest(FIXTURES), union_witness={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['union_witness'])

    previous = os.environ.get('CC')
    try:
        if args.cc:
            os.environ['CC'] = args.cc
        report = verify.run_gates((args.output or ROOT / 'build/union-cleanup-witness' / uuid.uuid4().hex).resolve(),
            args.timeout, gates=(verify.Gate('union-cleanup-witness', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Union witnesses', report['status'], '(static facts and Stage 0 reference, not F0 cleanup)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

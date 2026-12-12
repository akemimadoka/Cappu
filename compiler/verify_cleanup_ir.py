"""Check the F0 cleanup IR producer against hand-written priors.

The priors in cleanup-ir.json give, per function, every cleanup boundary
(B1-B4, B12 and B14) in plan Action order with its ordered items, and the
runtime flag table. A separately compiled query program reads the private Cleanup owner
through its public accessors in the VM and as a copied native executable with
an empty PATH. Mutations of the observation must be rejected, and the owner
must not be constructible, readable or replaceable from outside. Executing the
items (generated C11 and event traces) is a later unit and is not claimed.
"""
import argparse
import copy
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
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/cleanup-ir.json'
CAP = 160
# Host operations granted by name; destructor entries count as functions.
OPS = {'observe': 4, 'issue': 1, 'release': 2}
ACTIONS = {1: 'drop', 2: 'object'}
ROW = 'abcdefghij'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fixtures():
    data = json.loads(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('component') == 'cleanup-ir', 'wrong cleanup IR fixture scope')
    ids = [c['id'] for c in data['cases']] + [c['id'] for c in data['rejected']]
    require(ids == [f'C{i}' for i in (*range(900, 913), 916, 917, *range(918, 933), *range(4600, 4622), 913, 914, 915)],
            'missing cleanup IR cases')
    return data['cases'], data['rejected']


def driver():
    fields = ','.join(f'r{i}:Row' for i in range(CAP))
    values = ','.join(f'r{i}:pick(rows,{i})' for i in range(CAP))
    return '''import compiler::resource_cleanup as clean;import compiler::resource_plan as plan;import compiler::resource_flow as r;
import compiler::source as text;
struct Row{a:usize,b:usize,c:usize,d:usize,e:usize,f:usize,g:usize,h:usize,i:usize,j:usize}
struct Output{phase:usize,code:usize,at:usize,count:usize,''' + fields + '''}
fn row(a:usize,b:usize,c:usize,d:usize,e:usize,f:usize,g:usize,h:usize,i:usize,j:usize)->Row{return Row{a:a,b:b,c:c,d:d,e:e,f:f,g:g,h:h,i:i,j:j};}
fn zero()->Row{return row(0,0,0,0,0,0,0,0,0,0);}
fn pick(rows:&Vec<Row>,i:usize)->Row{if i<vec_len(rows){return vec_get_copy(rows,i);}return zero();}
fn add(rows:&mut Vec<Row>,x:Row)->bool{match vec_try_push(rows,x){None=>{return true;},Some(_)=>{return false;},};}
fn add_u(v:&mut Vec<usize>,x:usize)->bool{match vec_try_push(v,x){None=>{return true;},Some(_)=>{return false;},};}
// Root place kind, name token (temporary: root expression start; match
// storage: match keyword start; payload binding: its name) and up to three
// field IDs (+1) from the root. kind=2 items, kind=3 flags.
fn named(c:&clean::Cleanup,kind:usize,cell:usize,extra:usize,f:usize)->Row{
 let mut x=cell;let mut path=vec_new::<usize>();let mut more=true;
 while more{let k=r::cell(&c.program.checked,x);match k.parent{Some(parent)=>{match k.field{Some(fd)=>{if !add_u(&mut path,fd+1){return zero();}},None=>{return zero();},};x=parent;},None=>{more=false;},};}
 let place=r::place_info(&c.program.checked,r::cell(&c.program.checked,x).place);let mut s=0usize;let mut e=0usize;
 if place.kind==1{let t=r::parameter(&c.program.checked,place.root).name;s=t.start;e=t.end;}
 else if place.kind==2{match r::statement(&c.program.checked,r::local(&c.program.checked,place.root).statement).name{Some(t)=>{s=t.start;e=t.end;},None=>{},};}
 else if place.kind==3{s=r::node(&c.program.checked,place.root).start;e=s;}
 else if place.kind==4{let mut a=0usize;while a<r::match_arm_count(&c.program.checked){
   match r::match_arm(&c.program.checked,a).binding{Some(b)=>{if b==r::cell(&c.program.checked,x).place{match r::match_arm_syntax(&c.program.checked,a).binding{Some(t)=>{s=t.start;e=t.end;},None=>{},};}},None=>{},};a=a+1;}}
 else if place.kind==5{s=r::match_syntax(&c.program.checked,place.root).keyword.start;e=s;}
 let n=vec_len(&path);if n>3{return zero();}let mut g=0usize;let mut h=0usize;let mut i=0usize;
 if n>0{g=vec_get_copy(&path,n-1);}if n>1{h=vec_get_copy(&path,n-2);}if n>2{i=vec_get_copy(&path,n-3);}
 return row(kind,extra,n,place.kind as usize,s,e,g,h,i,f);
}
fn dump(c:&clean::Cleanup,rows:&mut Vec<Row>)->bool{
 let mut f=0usize;
 while f<r::function_count(&c.program.checked){let sig=r::signature(&c.program.checked,f);let mut d=0usize;if r::destructor_entry(&c.program.checked,f){d=1;}
  if !add(rows,row(5,f,sig.name.start,sig.name.end,d,0,0,0,0,0)){return false;}
  let acts=plan::function_actions(&c.program,f);let mut k=acts.start;
  while k<acts.start+acts.count{let a=plan::action(&c.program,k);
   if a.kind==3{let b=r::anchor(&c.program.checked,a.index);let g=clean::boundary_items(c,a.index);
    if (b.kind>=1&&b.kind<=4)||b.kind==12||b.kind==14{if !add(rows,row(1,b.kind as usize,f,g.count,a.index,0,0,0,0,0)){return false;}}
    else if g.count!=0{if !add(rows,row(6,b.kind as usize,f,g.count,a.index,0,0,0,0,0)){return false;}}
    let mut i=0usize;
    while i<g.count{let it=clean::item(c,g.start+i);let mut guard=0usize;match it.guard{Some(x)=>{guard=x+1;},None=>{},};
     let mut x=named(c,2,it.cell,0,f);x.b=(it.action as usize)*1000+guard;if !add(rows,x){return false;}i=i+1;}}
   k=k+1;}
  f=f+1;}
 let mut i=0usize;while i<clean::flag_count(c){let fl=clean::flag(c,i);
  match clean::cell_flag(c,fl.cell){Some(back)=>{if back!=i{return false;}},None=>{return false;},};
  if !add(rows,named(c,3,fl.cell,i,fl.function)){return false;}i=i+1;}
 i=0;while i<r::field_count(&c.program.checked){let fd=r::field(&c.program.checked,i);if !add(rows,row(4,i+1,fd.name.start,fd.name.end,0,0,0,0,0,0)){return false;}i=i+1;}
 return vec_len(rows)<=''' + str(CAP) + ''';
}
fn u32_at(raw:&Vec<u8>,at:usize)->usize{return (vec_get_copy(raw,at) as usize)+(vec_get_copy(raw,at+1) as usize)*256+(vec_get_copy(raw,at+2) as usize)*65536+(vec_get_copy(raw,at+3) as usize)*16777216;}
fn out(phase:usize,code:usize,at:usize,rows:&Vec<Row>)->Output{return Output{phase:phase,code:code,at:at,count:vec_len(rows),''' + values + '''};}
fn main()->Output{
 let empty=vec_new::<Row>();
 let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return out(255,status as usize,0,&empty);}
 if vec_len(&raw)<321||vec_get_copy(&raw,0)>64{return out(255,253,0,&empty);}
 let mut grants=vec_new::<r::Grant>();let mut i=0usize;let count=vec_get_copy(&raw,0) as usize;
 while i<count{let g=r::Grant{function:u32_at(&raw,1+i*5),operation:vec_get_copy(&raw,5+i*5)};match vec_try_push(&mut grants,g){None=>{},Some(_)=>{return out(255,252,0,&empty);},};i=i+1;}
 let mut bytes=vec_new::<u8>();i=321;while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){None=>{},Some(_)=>{return out(255,252,0,&empty);},};i=i+1;}
 match text::from_bytes(bytes){Err(_)=>{return out(255,254,0,&empty);},Ok(source)=>{match clean::analyze(source,64,&grants){
  Err(e)=>{return out(e.phase as usize,e.code as usize,e.position.byte_offset,&empty);},
  Ok(c)=>{let mut rows=vec_new::<Row>();if !dump(&c,&mut rows){return out(255,251,0,&empty);}return out(0,0,0,&rows);},}}};
}'''


def function_names(source):
    return [m.group(1) or 'drop' for m in re.finditer(r'\bfn\s+([A-Za-z_]\w*)\s*\(|\bdrop\s*\(\s*&mut\s+self\s*\)', source)]


def encode(source, grants=None):
    if grants is None:
        grants = [(i, OPS[n]) for i, n in enumerate(function_names(source)) if n in OPS]
    header = bytearray([len(grants)])
    for f, op in grants:
        header += struct.pack('<IB', f, op)
    require(len(header) <= 321, 'grant transport overflow')
    return bytes(header) + bytes(321 - len(header)) + source.encode('utf-8')


def decode(source, value):
    """Turn the query rows back into the prior notation."""
    require(type(value) is dict and set(value) == {'phase', 'code', 'at', 'count', *(f'r{i}' for i in range(CAP))}, 'wrong cleanup observation keys')
    if value['phase'] != 0:
        require(value['count'] == 0, 'rows with a failed cleanup')
        return dict(error=[value['phase'], value['code'], value['at']])
    require(0 < value['count'] <= CAP, 'cleanup observation capacity exceeded')
    rows = [value[f'r{i}'] for i in range(CAP)]
    for i, r in enumerate(rows):
        require(set(r) == set(ROW) and all(type(x) is int and x >= 0 for x in r.values()), 'invalid observation row')
        if i >= value['count']:
            require(all(x == 0 for x in r.values()), 'nonzero observation padding')
    rows = rows[:value['count']]
    raw = source.encode('utf-8')
    fields = {r['b']: raw[r['c']:r['d']].decode() for r in rows if r['a'] == 4}

    def name(r):
        require(r['d'] in (1, 2, 3, 4, 5) and r['c'] <= 3, 'unknown cleanup place')
        base = f"${r['e']}" if r['d'] == 3 else f"#{r['e']}" if r['d'] == 5 else raw[r['e']:r['f']].decode()
        require(base != '', 'unnamed cleanup place')
        return '.'.join([base] + [fields[x] for x in (r['g'], r['h'], r['i'])[:r['c']]])
    names, destructors, blocks, flags, current = {}, set(), {}, {}, None
    for r in rows:
        if r['a'] == 5:
            names[r['b']] = raw[r['c']:r['d']].decode()
            if r['e']:
                destructors.add(r['b'])
        elif r['a'] == 1:
            current = [r['b'], [], r['d']]; blocks.setdefault(r['c'], []).append(current)
        elif r['a'] == 6:
            raise ValueError(f"items on non-cleanup boundary B{r['b']}")
        elif r['a'] == 2:
            require(current is not None, 'item outside a boundary')
            action, guard = divmod(r['b'], 1000)
            require(action in ACTIONS, 'unknown cleanup action')
            current[1].append([name(r), guard, ACTIONS[action]])
        elif r['a'] == 3:
            require(r['b'] == sum(len(v) for v in flags.values()), 'flag order')
            flags.setdefault(r['j'], []).append(name(r))
        else:
            require(r['a'] == 4, 'unknown observation row')
    flag_names = [n for f in sorted(flags) for n in flags[f]]
    out = dict(functions={}, flags={}, destructors=[])
    for f, bl in blocks.items():
        for block in bl:
            require(len(block[1]) == block.pop(), 'boundary item count')
            for item in block[1]:
                item[1] = flag_names[item[1] - 1] if item[1] else None
        if f in destructors:
            out['destructors'].append(bl)
        else:
            require(names[f] not in out['functions'], 'duplicate function name')
            out['functions'][names[f]] = bl
    out['flags'] = {names[f]: sorted(v) for f, v in flags.items()}
    return out


def compare(case, observed):
    require('error' not in observed, f"{case['id']}: expected Cleanup, got {observed.get('error')}")
    require(observed['functions'] == case['functions'], f"{case['id']}: cleanup items {observed['functions']} differ from prior {case['functions']}")
    require(observed['flags'] == {k: sorted(v) for k, v in case['flags'].items()}, f"{case['id']}: flags {observed['flags']} differ from prior")
    # Every destructor body is written as empty: the receiver is a borrowed view.
    require(set(case['destructors'].values()) == {'empty'} and len(observed['destructors']) == len(case['destructors']),
            f"{case['id']}: destructor entries differ from prior")
    require(all(not items for blocks in observed['destructors'] for _, items in blocks), f"{case['id']}: destructor body has cleanup items")


def controls(case, observed):
    """Each mutation of a matching observation must be rejected."""
    applied = []

    def rejected(name, mutate):
        bad = copy.deepcopy(observed)
        if mutate(bad) is False:
            return
        try:
            compare(case, bad)
        except ValueError:
            applied.append(name)
        else:
            raise ValueError(f"{case['id']}: mutation {name} passed")

    def items(bad):
        return [items for blocks in bad['functions'].values() for _, items in blocks if items]

    def delete(bad):
        found = items(bad)
        if not found:
            return False
        found[0].pop()

    def swap(bad):
        for group in items(bad):
            if len(group) > 1 and group[0] != group[1]:
                group[0], group[1] = group[1], group[0]; return
        return False

    def unguard(bad):
        for group in items(bad):
            for item in group:
                if item[1] is not None:
                    item[1] = None; return
        return False

    def unflag(bad):
        for name, flags in bad['flags'].items():
            if flags:
                flags.pop(); return
        return False
    for name, mutate in (('delete', delete), ('swap', swap), ('unguard', unguard), ('unflag', unflag)):
        rejected(name, mutate)
    return applied


NOTE = 'extern fn observe(tag:usize);class Note{pub tag:usize,drop(&mut self){observe(self.tag);}}'


VALUE = (NOTE + 'union U{a:Note,b:usize}class V{priv tag:u8,priv payload:U,'
         'invariant((self.tag==0&&active(self.payload.a))||(self.tag==1&&active(self.payload.b)))pub match{A:a,B:b}}'
         'fn mkt(c:bool,t:usize)->V{if c{return V{tag:0,payload:U{a:Note{tag:t}}};}return V{tag:1,payload:U{b:t}};}'
         'struct Box{n:Note,m:usize}struct Pair{a:Note,b:Note}fn sink(a:Note,b:Note){}fn one(a:Note){}fn h(a:Note,b:bool){}')
# Value-producing matches are planned as whole statement values, arm tails and
# operand positions, including loop conditions and short-circuit right
# operands. These operand positions stay outside the unit (phase, code,
# anchor; the reported position is the first anchor after VALUE): an arm that
# may return while an earlier non-Copy operand of an enclosing expression is in
# flight (the checker does not own it, so the return could not clean it), also
# from a nested statement match, a later constructor field or a short-circuit
# right operand; a match with no normal arm in an if / while condition or an
# && / || / ! operand (elsewhere the plan ends the path there, B35); and an
# earlier operand whose temporary leaves a residue, which B12 must not clean.
OPERANDS = (
    ('value-match-inflight-short-circuit-return', 'fn g(c:bool){h(Note{tag:1},c&&match mkt(c,5){A(n)=>true,B(_)=>{return;}});}'
     'fn main(){g(true);}', 10, 'match mkt'),
    ('value-match-loop-no-normal', 'fn g(c:bool){while match mkt(c,5){A(_)=>{return;},B(_)=>{return;}}{}}fn main(){g(true);}',
     10, 'match mkt'),
    ('value-match-inflight-return', 'fn g(c:bool){sink(Note{tag:1},match mkt(c,5){A(n)=>n,B(_)=>{return;}});}fn main(){g(true);}',
     10, 'match mkt'),
    ('value-match-inflight-nested-return', 'fn g(c:bool){sink(Note{tag:1},match mkt(true,5){A(n)=>{'
     'let y=match mkt(c,6){A(m)=>m,B(_)=>{return;}};n},B(_)=>Note{tag:2}});}fn main(){g(true);}', 10, 'match mkt'),
    ('value-match-inflight-field-return', 'fn g(c:bool){sink(Note{tag:1},Note{tag:match mkt(c,5){A(n)=>n.tag,B(_)=>{return;}}});}'
     'fn main(){g(true);}', 10, 'match mkt'),
    ('value-match-no-normal-if', 'fn g(c:bool){if match mkt(c,5){A(_)=>{return;},B(_)=>{return;}}{one(Note{tag:1});}}'
     'fn main(){g(true);}', 10, 'match mkt'),
    ('value-match-no-normal-and', 'fn g(c:bool)->bool{return c&&match mkt(c,5){A(_)=>{return true;},B(_)=>{return false;}};}'
     'fn main(){let _=g(true);}', 10, 'match mkt'),
    ('value-match-no-normal-not', 'fn g(c:bool)->bool{return !match mkt(c,5){A(_)=>{return true;},B(_)=>{return false;}};}'
     'fn main(){let _=g(true);}', 10, 'match mkt'),
    ('value-match-operand-residue', 'fn main(){sink(Pair{a:Note{tag:1},b:Note{tag:2}}.a,match mkt(true,5){A(n)=>n,B(_)=>Note{tag:3}});}',
     11, '=>'),
)



def scope_cases():
    """Programs outside the cleanup IR, with the expected phase/code/position.

    A bare union needing cleanup has no active-member witness; its owner's
    scope exit reports 11/10. The operand positions in OPERANDS report at
    their anchor.
    """
    union = NOTE + 'union U{a:Note,b:usize}fn main(){let u=U{a:Note{tag:1}};observe(7);}'
    cases = [('bare-union-owner', union, [11, 10, union.index('main')])]
    for name, body, phase, at in OPERANDS:
        source = VALUE + body
        cases.append((name, source, [phase, 10, source.index(at, len(VALUE))]))
    return cases


OWNER_CONTROLS = [
    ('private-data', 'fn bad(c:&k::Cleanup){let _=c.data;}', 'E1012'),
    ('external-construct', 'import compiler::resource_plan as p;fn bad(q:p::Program)->k::Cleanup{return k::Cleanup{program:q};}', 'E1012'),
    ('program-for-cleanup', 'import compiler::resource_plan as p;fn bad(q:p::Program)->k::Cleanup{return q;}', 'E2001'),
    ('checked-for-program', 'import compiler::resource_flow as f;fn bad(q:f::Checked){let _=k::lower(q);}', 'E2001'),
]


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', cleanup_ir_verified=False, cleanup_execution_verified=False, cases=[], owner_controls=[])
    cases, rejected = fixtures()
    root = recorder.directory / 'cleanup-ir'; root.mkdir()
    standalone = root / 'standalone'; standalone.mkdir()
    (root / 'main.cappu').write_bytes(driver().encode())
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc])
    copied = standalone / binary.name; shutil.copy2(binary, copied)
    result.update(binary_sha256=digest(copied), c_sha256=digest(binary.with_suffix('.c')))

    def observe(case_id, source, grants=None):
        folder = root / case_id; folder.mkdir()
        payload = folder / 'input.bin'; payload.write_bytes(encode(source, grants))
        seen = []
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            text = recorder.run([*command, '--input', payload, '--fuel', '200000000'], cwd=standalone,
                                env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            raw = protocol.decode(text)
            require(type(raw) is dict and raw.get('status') == 'returned', f'{case_id}: query did not return')
            seen.append(raw['value'])
        require(protocol.exact(seen[0], seen[1]), f'{case_id}: VM/native cleanup observations differ')
        return decode(source, seen[1]), digest(payload)
    mutations = 0
    for case in cases:
        observed, sha = observe(case['id'], case['source'])
        compare(case, observed)
        mutations += len(controls(case, observed))
        result['cases'].append(dict(id=case['id'], status='passed', input_sha256=sha))
    for case in rejected:
        observed, sha = observe(case['id'], case['source'])
        require('error' in observed and observed['error'][0] < 10, f"{case['id']}: must be rejected before plan and cleanup lowering: {observed}")
        result['cases'].append(dict(id=case['id'], status='rejected', error=observed['error'], input_sha256=sha))
    result['scope_controls'] = []
    for name, source, want in scope_cases():
        observed, _ = observe(name, source)
        require(observed.get('error') == want, f'{name}: must be outside the cleanup scope: {observed}')
        result['scope_controls'].append(name)
    for name, body, code in OWNER_CONTROLS:
        folder = root / name; folder.mkdir()
        (folder / 'main.cappu').write_text('import compiler::resource_cleanup as k;' + body + 'fn main(){}', encoding='utf-8')
        m = folder / 'cappu.toml'
        m.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
        target = folder / 'forbidden.exe'
        for command in ([compiler, 'check', m], [compiler, 'build', m, '-o', target, '--cc', cc]):
            text = recorder.run(command, expected=1)
            require('error[' + code + ']' in text and not target.exists()
                    and not target.with_suffix('.c').exists(), f'cleanup owner control {name} failed')
        result['owner_controls'].append(name)
    result.update(status='passed', cleanup_ir_verified=True, mutation_controls=mutations)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', required=True, type=Path); p.add_argument('--cc'); p.add_argument('--output', type=Path)
    p.add_argument('--timeout', type=float, default=900); args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error('--timeout must be positive')

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), cleanup_ir_manifest_sha256=digest(FIXTURES), cleanup_ir={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['cleanup_ir'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/cleanup-ir' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('cleanup-ir', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"Cleanup IR {report['status']} (items only, not execution): {directory / 'report.json'}")
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

"""Check the minimal class destructor frontend against written priors.

Covers parsing, the compiler-only entry, definition-time checks, the borrowed
receiver view, partial-move rejection and fail-closed consumers. Cleanup
execution of destructor bodies is not claimed here.
"""
import argparse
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
from compiler.verify_lexer import COMPILER_MANIFEST, digest

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/destructor-frontend.json'
KEYS = {'phase', 'code', 'at', 'destructors', 'entry', 'owner_declaration', 'plan_phase', 'plan_code', 'plan_at',
        'old_phase', 'old_code', 'old_at'}

# When a source starts with `extern`, function 0 is `extern fn observe(tag:usize)`,
# granted as operation 4; other sources have no host functions.
DRIVER = '''import compiler::resource_flow as c;import compiler::resource_plan as plan;import compiler::resource_cleanup as clean;import compiler::types as old;import compiler::source as text;
type Out = {phase:u8,code:u8,at:usize,destructors:usize,entry:bool,owner_declaration:usize,plan_phase:u8,plan_code:u8,plan_at:usize,old_phase:u8,old_code:u8,old_at:usize};
fn blank(phase:u8,code:u8,at:usize)->Out{return Out{phase:phase,code:code,at:at,destructors:0,entry:false,owner_declaration:0,plan_phase:0,plan_code:0,plan_at:0,old_phase:0,old_code:0,old_at:0};}
fn main()->Out{let mut b=vec_new::<u8>();if io_read_input(&mut b)!=0{return blank(255,0,0);}
 let mut copy=vec_new::<u8>();let mut i=0usize;while i<vec_len(&b){match vec_try_push(&mut copy,vec_get_copy(&b,i)){None=>{},Some(_)=>{return blank(253,0,0);},};i=i+1;}
 let granted=vec_len(&b)!=0&&vec_get_copy(&b,0)==101;let mut op=0u8;let mut oc=0u8;let mut oa=0usize;
 match text::from_bytes(copy){Err(_)=>{return blank(254,0,0);},Ok(s)=>{match old::analyze(s,64){Err(e)=>{op=e.phase;oc=e.code;oa=e.position.byte_offset;},Ok(_)=>{},}},};
 match text::from_bytes(b){Err(_)=>{return blank(254,0,0);},Ok(s)=>{
  let mut g=vec_new::<c::Grant>();if granted{match vec_try_push(&mut g,c::Grant{function:0,operation:4}){None=>{},Some(_)=>{return blank(253,0,0);},};}
  match c::analyze(s,64,&g){Err(e)=>{let mut o=blank(e.phase,e.code,e.position.byte_offset);o.old_phase=op;o.old_code=oc;o.old_at=oa;return o;},
   Ok(p)=>{let n=c::destructor_count(&p);let mut o=blank(0,0,0);o.destructors=n;o.old_phase=op;o.old_code=oc;o.old_at=oa;
    if n!=0{let d=c::destructor(&p,0);o.entry=c::destructor_entry(&p,d.function);o.owner_declaration=c::type_info(&p,d.type_id).declaration;}
    match plan::lower(p){Err(e)=>{o.plan_phase=e.phase;o.plan_code=e.code;o.plan_at=e.position.byte_offset;},
     Ok(q)=>{match clean::lower(q){Err(e)=>{o.plan_phase=e.phase;o.plan_code=e.code;o.plan_at=e.position.byte_offset;},Ok(_)=>{},}},};
    return o;},}
 },};}
'''


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fixtures():
    data = json.loads(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 'cappu.f0.destructor-frontend.v1', 'wrong destructor fixture schema')
    ids = [c['id'] for c in data['cases']]
    require(len(ids) == len(set(ids)) and ids == sorted(ids), 'destructor case IDs must be unique and sorted')
    return data['cases']


def expected_output(case):
    e = case['expected']
    out = dict.fromkeys(KEYS, 0)
    out['entry'] = False
    if e['status'] == 'rejected':
        out.update(phase=e['phase'], code=e['code'], at=e['at'])
        out.update(old_phase=None)  # the old frontend result is not a prior for rejected cases
    else:
        require(e['status'] == 'checked', 'unknown destructor case status')
        plan = e['plan'] or {'phase': 0, 'code': 0, 'at': 0}  # null: plan and cleanup lowering succeed
        out.update(destructors=e['destructors'], entry=e['entry'], owner_declaration=e['owner_declaration'],
                   plan_phase=plan['phase'], plan_code=plan['code'], plan_at=plan['at'],
                   old_phase=e['old_frontend']['phase'], old_code=e['old_frontend']['code'], old_at=e['old_frontend']['at'])
    return out


def compare(case, value):
    require(type(value) is dict and set(value) == KEYS, 'wrong destructor observation keys')
    want = expected_output(case)
    if want['old_phase'] is None:
        for k in ('old_phase', 'old_code', 'old_at'):
            want[k] = value[k]
    if not protocol.exact(value, want):
        raise ValueError(f"{case['id']}: destructor observation {value} differs from prior {want}")


def check(case, output):
    raw = protocol.decode(output)
    require(type(raw) is dict and raw.get('status') == 'returned', f"{case['id']}: driver did not return")
    compare(case, raw['value'])
    return raw['value']


def controls(case, value):
    """Each changed prior must be rejected, so the comparison is not vacuous."""
    done = []
    for key in sorted(KEYS):
        bad = dict(value)
        bad[key] = (not bad[key]) if type(bad[key]) is bool else bad[key] + 1
        try:
            compare(case, bad)
        except ValueError:
            done.append(key)
        else:
            if not (key.startswith('old_') and case['expected']['status'] == 'rejected'):
                raise ValueError(f"{case['id']}: mutated {key} passed")
    return done


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', destructor_frontend_verified=False, cleanup_execution_verified=False, cases=[])
    root = recorder.directory / 'resource-destructors'; root.mkdir()
    standalone = root / 'standalone'; standalone.mkdir()
    (root / 'main.cappu').write_bytes(DRIVER.encode())
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc])
    copied = standalone / binary.name; shutil.copy2(binary, copied)
    result.update(binary_sha256=digest(copied), c_sha256=digest(binary.with_suffix('.c')))
    control_count = 0
    for case in fixtures():
        folder = root / case['id']; folder.mkdir()
        source = folder / 'input.cappu'; source.write_bytes(case['source'].encode())
        outputs = []
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            out = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            outputs.append(check(case, out))
        require(protocol.exact(outputs[0], outputs[1]), f"{case['id']}: VM/native destructor observations differ")
        control_count += len(controls(case, outputs[1]))
        result['cases'].append(dict(id=case['id'], status='passed', source_sha256=digest(source)))
    result.update(status='passed', destructor_frontend_verified=True, mutation_controls=control_count)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', required=True, type=Path); p.add_argument('--cc'); p.add_argument('--output', type=Path)
    p.add_argument('--timeout', type=float, default=600); args = p.parse_args(argv)
    if args.timeout <= 0:
        p.error('--timeout must be positive')

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), resource_destructors_manifest_sha256=digest(FIXTURES), resource_destructors={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['resource_destructors'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/resource-destructors' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('resource-destructors', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"Resource destructors {report['status']} (scoped): {directory / 'report.json'}")
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

"""Check F0 generic call inference (F04 G3a) against Stage 0; the instance table only, no instance checking or execution."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_generic_syntax import EXIT, position_of
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/generics/instances.json'
IDS = [f'G3-{i:02d}' for i in range(1, 19)]
PRIMITIVES = {0: '()', 1: 'i32', 2: 'bool', 3: 'u8', 4: 'u32', 5: 'usize'}
# F0 typed (phase 5) codes: 20 = E2012 (cannot infer / conflicting type
# argument), 21 = E2013 (bound not satisfied), 8 = E2001 (an unsuffixed literal
# argument against the solved type). A generic call inside a generic body
# (G3c) is an instance whose arguments may be the caller's type parameters.
RULES = {(5, 20): 'E2012', (5, 21): 'E2013', (5, 8): 'E2001'}
LIMIT = 4


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('generic_instance_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(data.get('schema') == 1 and data.get('scope') == 'f0-generic-instances', 'wrong generic instance scope')
    cases = data['cases']
    require([c['id'] for c in cases] == IDS, 'missing generic instance cases')
    for c in cases:
        s, f = c['stage0'], c['f0']
        if 'instances' in f:
            require(s == {'status': 'ok'} and set(f) == {'instances'} and 0 < len(f['instances']) <= LIMIT,
                    f"{c['id']}: instances need an accepted program")
            for n in f['instances']:
                require(set(n) == {'function', 'line', 'column', 'arguments'} and 0 < len(n['arguments']) <= 2,
                        f"{c['id']}: wrong instance shape")
        else:
            require(set(f) == {'phase', 'code', 'line', 'column'}, f"{c['id']}: wrong F0 expectation shape")
            require(s['status'] != 'ok', f"{c['id']}: an accepted program needs instances")
            require(RULES.get((f['phase'], f['code'])) == s['code'] and (s['line'], s['column']) == (f['line'], f['column']),
                        f"{c['id']}: F0 and Stage 0 disagree")
    return cases


def driver():
    return ('import compiler::resource_typed as typed;import compiler::source as text;'
            'type Arg={id:usize,kind:u8,declaration:usize,caps:usize};'
            'type Inst={function:usize,at:usize,n:usize,a0:Arg,a1:Arg};'
            'type Output={error:Option<typed::Diagnostic>,count:usize,i0:Inst,i1:Inst,i2:Inst,i3:Inst};'
            'fn zero()->Arg{return Arg{id:0,kind:0,declaration:0,caps:0};}'
            'fn arg(p:&typed::BodyTypes,n:typed::Instance,j:usize)->Arg{if j>=n.arguments.count{return zero();}'
            'let id=typed::instance_argument(p,n.arguments.start+j);let t=typed::type_info(p,id);'
            'if t.kind==6{let mut k=0usize;while k<typed::type_parameter_count(p){if typed::type_parameter_type(p,k)==id{'
            'return Arg{id:id,kind:6,declaration:k,caps:0};}k=k+1;}}'
            'return Arg{id:id,kind:t.kind,declaration:typed::type_info(p,t.base).declaration,caps:t.capabilities.count};}'
            'fn inst(p:&typed::BodyTypes,i:usize)->Inst{if i>=typed::instance_count(p){return Inst{function:0,at:0,n:0,a0:zero(),a1:zero()};}'
            'let n=typed::instance(p,i);return Inst{function:n.function,at:n.at,n:n.arguments.count,a0:arg(p,n,0),a1:arg(p,n,1)};}'
            'fn main()->Output{let mut b=vec_new::<u8>();let e=Inst{function:0,at:0,n:0,a0:zero(),a1:zero()};'
            'let mut o=Output{error:None,count:0,i0:e,i1:e,i2:e,i3:e};if io_read_input(&mut b)!=0{return o;}'
            'match text::from_bytes(b){Err(_)=>{},Ok(s)=>{match typed::analyze_instances(s,64){Err(x)=>{o.error=Some(x);},'
            'Ok(p)=>{o.count=typed::instance_count(&p);o.i0=inst(&p,0);o.i1=inst(&p,1);o.i2=inst(&p,2);o.i3=inst(&p,3);},};},};'
            'return o;}')


def spelling(source, arg):
    """Name a solved argument from source declarations; capabilities are counted."""
    if arg['kind'] == 0:
        return PRIMITIVES[arg['id']]
    if arg['kind'] == 6:
        params = [n for group in re.findall(r'\bfn\s+[A-Za-z_]\w*\s*<([^>]*)>', source)
                  for n in re.findall(r'(?:^|,)\s*([A-Za-z_]\w*)', group)]
        require(arg['declaration'] < len(params), 'instance argument names no type parameter')
        return params[arg['declaration']]
    names = re.findall(r'\b(?:type|class)\s+([A-Za-z_]\w*)', source)
    require(arg['declaration'] < len(names), 'instance argument names no declaration')
    return names[arg['declaration']] + ('' if arg['caps'] == 0 else f"+{arg['caps']}")


def check(case, output):
    value = protocol.decode(output)
    require(type(value) is dict and value.get('status') == 'returned', f"{case['id']}: query did not return")
    v, f, source = value['value'], case['f0'], case['source']
    if 'instances' not in f:
        e = dict(phase=f['phase'], code=f['code'], position=position_of(source.encode(), f))
        require(protocol.exact(v['error'], {'Some': e}) and v['count'] == 0, f"{case['id']}: wrong F0 generic call diagnostic")
        return
    require(protocol.exact(v['error'], {'None': True}) and v['count'] == len(f['instances']), f"{case['id']}: wrong instance count")
    functions = re.findall(r'\bfn\s+([A-Za-z_]\w*)', source)
    for i, n in enumerate(f['instances']):
        row = v[f'i{i}']
        at = position_of(source.encode(), n)['byte_offset']
        observed = dict(function=functions[row['function']], line=n['line'] if row['at'] == at else None, column=n['column'],
                        arguments=[spelling(source, row[a]) for a in ('a0', 'a1')[:row['n']]])
        require(observed == n, f"{case['id']}: instance {i} observed {observed!r}")


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', generic_instances_verified=False, cases=[])
    root = recorder.directory / 'generic-instances'
    root.mkdir()
    standalone = root / 'standalone'
    standalone.mkdir()
    folder = root / 'driver'
    folder.mkdir()
    (folder / 'main.cappu').write_text(driver(), encoding='utf-8')
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix())
                        + '\nstd=' + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
    binary = folder / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = standalone / binary.name
    shutil.copy2(binary, copied)
    checked = []
    for case in fixtures():
        source = root / (case['id'] + '.cappu')
        source.write_bytes(case['source'].encode())
        row = dict(id=case['id'], status='incomplete', source_sha256=digest(source))
        result['cases'].append(row)
        s = case['stage0']
        if s['status'] == 'ok':
            recorder.run([compiler, 'check', source], kind='decision_mismatch')
        else:
            out = recorder.run([compiler, 'check', source], expected=EXIT.get(s['code'], 1), kind='decision_mismatch')
            require(f"{source.name}:{s['line']}:{s['column']}: error[{s['code']}]" in out,
                    f"{case['id']}: Stage 0 did not report {s['code']} at {s['line']}:{s['column']}")
        checked.append((case, source, row))
    queries = [['--input', source, '--fuel', '50000000'] for _, source, _ in checked]
    vm = vm_queries(recorder, compiler, manifest, standalone, queries)
    for i, (case, source, row) in enumerate(checked):
        check(case, vm[i])
        check(case, recorder.run([copied, '--input', source, '--fuel', '50000000'], cwd=standalone,
                                 env={**os.environ, 'PATH': ''}))
        row['status'] = 'passed'
    result.update(status='passed', generic_instances_verified=True, instance_checking=False)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args(argv)

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), generic_instances={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['generic_instances'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('generic-instances', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('generic-instances ' + report['status'] + ' (instance table only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

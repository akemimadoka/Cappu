"""Check conditional original identities and fresh ordinary outputs, not execution."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path

from compiler import verify_resource_flow as flow
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/variants/conditional-fresh-output.json'
KEYS = ('phase', 'code', 'at', 'routes', 'outputs', 'may_fresh', 'caps', 'rigid', 'fresh')


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    flow.require(type(data['schema']) is int and data['schema'] == 1
                 and data['component'] == 'conditional-fresh-output'
                 and data['scope'] == 'checked-ordinary-output-not-user-execution', 'wrong fresh output scope')
    rows = data['cases']
    flow.require([c['id'] for c in rows] == [f'C{i}' for i in range(4500, 4520)]
                 and len({c['name'] for c in rows}) == len(rows), 'missing fresh output cases')
    for c in rows:
        flow.require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'fresh output Source changed')
        expected_grants = [[1, 2], [2, 2], [3, 2]] if c['id'] == 'C4519' else [[0, 1], [1, 2], [2, 2], [3, 2]]
        flow.require(c['grants'] == expected_grants, 'unexpected explicit host bindings')
        flow.require(c['source'].count('fn ' + c['focus'] + '(') == 1, 'ambiguous focus function')
        flow.require(set(c['expected']) == set(KEYS)
                     and all(type(v) is int and v >= 0 for v in c['expected'].values()), 'invalid exact fresh output prior')
    return rows


def encode(case, factory='source'):
    flow.require(factory in ('source', 'explicit'), 'unknown factory')
    at = case['source'].index('fn ' + case['focus'] + '(') + 3
    grants = case['grants']
    packed = bytes([factory == 'source']) + at.to_bytes(4, 'little') + bytes([len(grants)])
    for function, operation in grants:
        packed += function.to_bytes(4, 'little') + bytes([operation])
    return packed + case['source'].encode()


def driver():
    return '''import compiler::source as text;import compiler::resource_flow as r;
import compiler::resource_model as model;import compiler::resource_contracts as contracts;
import std::result as result;
type Out = {phase:u8,code:u8,at:usize,routes:usize,outputs:usize,may_fresh:usize,caps:usize,rigid:usize,fresh:usize};
fn out(phase:u8,code:u8,at:usize)->Out{return Out{phase:phase,code:code,at:at,routes:0,outputs:0,may_fresh:0,caps:0,rigid:0,fresh:0};}
fn checked(s:text::Source,grants:&Vec<r::Grant>,source:bool)->result::Result<r::Checked,r::Diagnostic>{
if source{return r::analyze(s,64,grants);}
match model::analyze_results(s){Err(e)=>{return result::err::<r::Checked,r::Diagnostic>(r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},Ok(m)=>{
match contracts::resolve(m,64){Err(e)=>{return result::err::<r::Checked,r::Diagnostic>(r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},Ok(c)=>{return r::check(c,grants);}};}};}
fn main()->Out{let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0||vec_len(&raw)<6||vec_get_copy(&raw,0)>1{return out(255,255,0);}
let source=vec_get_copy(&raw,0)==1;let focus=(vec_get_copy(&raw,1) as usize)+(vec_get_copy(&raw,2) as usize)*256+(vec_get_copy(&raw,3) as usize)*65536+(vec_get_copy(&raw,4) as usize)*16777216;
let count=vec_get_copy(&raw,5) as usize;let mut offset=6usize;let mut grants=vec_new::<r::Grant>();let mut i=0usize;
while i<count{if vec_len(&raw)-offset<5{return out(255,255,0);}
let f=(vec_get_copy(&raw,offset) as usize)+(vec_get_copy(&raw,offset+1) as usize)*256+(vec_get_copy(&raw,offset+2) as usize)*65536+(vec_get_copy(&raw,offset+3) as usize)*16777216;
match vec_try_push(&mut grants,r::Grant{function:f,operation:vec_get_copy(&raw,offset+4)}){Some(_)=>{return out(255,252,0);},None=>{}};offset=offset+5;i=i+1;}
let mut bytes=vec_new::<u8>();i=offset;while i<vec_len(&raw){match vec_try_push(&mut bytes,vec_get_copy(&raw,i)){Some(_)=>{return out(255,252,0);},None=>{}};i=i+1;}
match text::from_bytes(bytes){Err(_)=>{return out(255,254,0);},Ok(s)=>{match checked(s,&grants,source){Err(e)=>{return out(e.phase,e.code,e.position.byte_offset);},Ok(p)=>{
let mut f=r::function_count(&p);i=0;while i<r::function_count(&p){if r::signature(&p,i).name.start==focus{f=i;}i=i+1;}if f==r::function_count(&p){return out(255,250,0);}
let mut observed=out(0,0,0);let contract=r::contract(&p,f);observed.outputs=contract.outputs.count;
i=0;while i<contract.outputs.count{let leaf=contract.outputs.start+i;if r::output_may_be_fresh(&p,leaf){observed.may_fresh=observed.may_fresh+1;}observed.caps=observed.caps+r::type_info(&p,r::leaf(&p,leaf).type_id).capabilities.count;i=i+1;}
i=0;while i<r::route_count(&p){if r::route_info(&p,i).function==f{observed.routes=observed.routes+1;}i=i+1;}
i=0;while i<r::origin_count(&p){let origin=r::origin(&p,i);if origin.function==f{if origin.kind==1{observed.rigid=observed.rigid+1;}else{observed.fresh=observed.fresh+1;}}i=i+1;}
return observed;}};}};}
'''


def check(case, raw):
    actual = protocol.decode(raw)
    flow.require(protocol.exact(actual, protocol.returned(case['expected'])),
                 case['id'] + ' fresh output differs: ' + str(actual))
    return actual['value']


def controls(case, value):
    names = []
    for key in KEYS:
        bad = copy.deepcopy(value)
        bad[key] += 1
        try:
            check(case, json.dumps(protocol.returned(bad)))
        except ValueError:
            names.append(key)
        else:
            raise ValueError('accepted fresh output mutation: ' + key)
    return names


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', conditional_fresh_output_verified=False,
                  user_execution_verified=False, manifest_sha256=digest(FIXTURES), cases=[], controls=[])
    root = recorder.directory / 'conditional-fresh-output'
    root.mkdir()
    (root / 'main.cappu').write_text(driver(), encoding='utf-8', newline='\n')
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + '\nstd='
                        + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8', newline='\n')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '--cc', cc, '-o', binary, *QUERY_BUILD])
    isolated = root / 'standalone'
    isolated.mkdir()
    native = isolated / binary.name
    binary.replace(native)
    for case in fixtures():
        values = []
        for factory in ('source', 'explicit'):
            packed = root / (case['id'] + '-' + factory + '.bin')
            packed.write_bytes(encode(case, factory))
            for mode, command in [('vm', [compiler, 'run', manifest]), ('native', [native])]:
                raw = recorder.run([*command, '--input', packed, '--fuel', '200000000'], cwd=isolated,
                                   env={**os.environ, 'PATH': ''} if mode == 'native' else None)
                (root / (case['id'] + '-' + factory + '-' + mode + '.json')).write_text(raw, encoding='utf-8')
                values.append(check(case, raw))
        flow.require(all(protocol.exact(values[0], value) for value in values[1:]), case['id'] + ' factory/VM/native differ')
        if case['id'] in ('C4500', 'C4502', 'C4505', 'C4508', 'C4511', 'C4516', 'C4518'):
            result['controls'].extend(case['id'] + ':' + key for key in controls(case, values[0]))
        result['cases'].append(dict(id=case['id'], status='passed'))
    result.update(status='passed', conditional_fresh_output_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)

    def run(ctx):
        ctx.report['conditional_fresh_output'] = {}
        accept(ctx.recorder, args.cappu.resolve(), ctx.cc, ctx.report['conditional_fresh_output'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('conditional-fresh-output', run, tools=('cc',)),), complete_acceptance=False)
    print('conditional-fresh-output ' + report['status'])
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

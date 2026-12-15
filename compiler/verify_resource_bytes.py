"""Check fixed u8 byte literals, decoded tags, and original resource obligations."""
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
from compiler import verify_resource_flow as flow
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/byte-literals.json'
CAPACITY = 8
ZERO_LITERAL = dict(kind=0, type_id=0, start=0, end=0, value=0)
ZERO_CASE = dict(value=0, negative=False, member=0, at=0)


def require(test, message):
    if not test:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(data.get('schema') == 1 and type(data['schema']) is int
            and data.get('component') == 'resource-byte-literals'
            and data.get('range') == 'C3500-C3599', 'wrong byte literal scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(3500, 3534)]
            and len({c['name'] for c in cases}) == 34, 'incomplete byte literal matrix')
    require(sum('data' in c['expected'] for c in cases) == 20, 'missing byte success/rejection controls')
    import hashlib
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'changed frozen byte source')
        require(c['bits'] == 64 and type(c['bits']) is int and c['fuel'] == 50000000
                and type(c['fuel']) is int and len(c['grants']) <= flow.GRANTS, 'wrong byte input budget')
        if 'data' in c['expected']:
            require(all(len(c['expected']['data'][key]) <= CAPACITY for key in ('literals', 'cases')),
                    'byte observer capacity exceeded')
    return cases


def encode(case):
    return flow.encode(dict(case, queries=[]))


def driver():
    fields = ','.join(f'l{i}:Literal' for i in range(CAPACITY))
    fields += ',' + ','.join(f'c{i}:Case' for i in range(CAPACITY))
    values = ','.join(f'l{i}:literal(p,{i})' for i in range(CAPACITY))
    values += ',' + ','.join(f'c{i}:tag(s,{i})' for i in range(CAPACITY))
    return '''import compiler::resource_flow as r;import compiler::resource_storage as storage;
import compiler::source as text;
type Literal = {kind:u8,type_id:usize,start:usize,end:usize,value:u8};
type Case = {value:usize,negative:bool,member:usize,at:usize};
type Data = {literals:usize,cases:usize,''' + fields + '''};
type Output = {data:Option<Data>,error:Option<r::Diagnostic>};
fn failure(code:u8)->Output{return Output{data:None,error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}
fn source(raw:&Vec<u8>)->Option<text::Source>{let mut b=vec_new::<u8>();let mut i=394usize;
 while i<vec_len(raw){match vec_try_push(&mut b,vec_get_copy(raw,i)){None=>{},Some(_)=>{return None;},};i=i+1;}
 match text::from_bytes(b){Ok(s)=>{return Some(s);},Err(_)=>{return None;},};}
fn literal(p:&r::Checked,q:usize)->Literal{let mut i=0usize;let mut seen=0usize;
 while i<r::value_count(p){let n=r::node(p,i);if n.kind==1 && r::source_byte(p,n.start)==98{
  if seen==q{return Literal{kind:n.kind,type_id:n.type_id,start:n.start,end:n.end,value:r::byte_literal(p,n.start)};}seen=seen+1;}i=i+1;}
 return Literal{kind:0,type_id:0,start:0,end:0,value:0};}
fn tag(p:&storage::Prepared,i:usize)->Case{if i<storage::tag_case_count(p){let t=storage::tag_case(p,i);return Case{value:t.value,negative:t.negative,member:t.member,at:t.at};}
 return Case{value:0,negative:false,member:0,at:0};}
fn collect(p:&r::Checked,s:&storage::Prepared)->Data{let mut i=0usize;let mut count=0usize;
 while i<r::value_count(p){let n=r::node(p,i);if n.kind==1 && r::source_byte(p,n.start)==98{count=count+1;}i=i+1;}
 return Data{literals:count,cases:storage::tag_case_count(s),''' + values + '''};}
fn u32_at(b:&Vec<u8>,i:usize)->usize{return(vec_get_copy(b,i)as usize)+(vec_get_copy(b,i+1)as usize)*256+(vec_get_copy(b,i+2)as usize)*65536+(vec_get_copy(b,i+3)as usize)*16777216;}
fn main()->Output{let mut raw=vec_new::<u8>();let status=io_read_input(&mut raw);if status!=0{return failure(status);}
 if vec_len(&raw)<394 || vec_get_copy(&raw,0)>64{return failure(253);}
 let mut grants=vec_new::<r::Grant>();let mut i=0usize;while i<(vec_get_copy(&raw,0)as usize){let g=r::Grant{function:u32_at(&raw,1+i*5),operation:vec_get_copy(&raw,5+i*5)};
  match vec_try_push(&mut grants,g){None=>{},Some(_)=>{return failure(252);},};i=i+1;}
 match source(&raw){None=>{return failure(254);},Some(s)=>{match r::analyze(s,64,&grants){Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{
  match source(&raw){None=>{return failure(254);},Some(s)=>{match storage::analyze(s,64){Err(_)=>{return failure(251);},Ok(prepared)=>{
   return Output{data:Some(collect(&p,&prepared)),error:None};},}}}
 },}}};
}'''


def expected_output(case):
    e = case['expected']
    if 'error' in e:
        x = e['error']
        return dict(data={'None': True}, error={'Some': dict(phase=x['phase'], code=x['code'],
                    position=position(case['source'].encode(), x['byte_offset']))})
    d = e['data']; data = dict(literals=len(d['literals']), cases=len(d['cases']))
    for i in range(CAPACITY):
        data[f'l{i}'] = copy.deepcopy(d['literals'][i] if i < len(d['literals']) else ZERO_LITERAL)
        data[f'c{i}'] = copy.deepcopy(d['cases'][i] if i < len(d['cases']) else ZERO_CASE)
    return dict(data={'Some': data}, error={'None': True})


def check(case, output):
    raw = protocol.decode(output)
    require(type(raw) is dict, 'byte output must be an object')
    # Runtime nodes are postorder. Canonicalize just their order; retain every
    # original byte span, type, kind and decoded value, including unused rows.
    if 'data' in case['expected']:
        require(protocol.exact({**raw, 'value': None}, protocol.returned(None)), 'wrong byte output protocol')
        value = raw['value']
        require(type(value) is dict and set(value) == {'data', 'error'}
                and type(value['data']) is dict and set(value['data']) == {'Some'}, 'missing byte data owner')
        require(type(value['data']['Some']) is dict, 'byte data must be an object')
        d = value['data']['Some']
        require(set(d) == {'literals', 'cases'} | {f'l{i}' for i in range(CAPACITY)}
                | {f'c{i}' for i in range(CAPACITY)}, 'wrong byte data fields')
        count = d['literals']
        require(type(count) is int and 0 <= count <= CAPACITY, 'invalid byte observation count')
        for i in range(count):
            require(type(d[f'l{i}']) is dict and type(d[f'l{i}'].get('start')) is int,
                    'invalid byte literal row')
        literals = sorted((d[f'l{i}'] for i in range(count)), key=lambda x: x['start'])
        for i, row in enumerate(literals):
            d[f'l{i}'] = row
    protocol.require_equal(case, raw, protocol.returned(expected_output(case)), 'resource_byte_mismatch')
    return raw


def negative_controls(case):
    from compiler.verify_resource_storage import scalar_paths
    value = protocol.returned(expected_output(case)); count = 0
    for path, old in scalar_paths(value):
        bad = copy.deepcopy(value); cursor = bad
        for key in path[:-1]:
            cursor = cursor[key]
        cursor[path[-1]] = not old if type(old) is bool else (old + '!' if type(old) is str else old + 1)
        try:
            check(case, json.dumps(bad))
        except (ValueError, KeyError, TypeError):
            count += 1
        else:
            raise ValueError('changed byte observation passed: ' + repr(path))
    return count


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', resource_byte_literals_verified=False, user_codegen_verified=False,
                  cleanup_verified=False, cases=[], mutations=0, manifest_sha256=digest(FIXTURES))
    root = recorder.directory / 'resource-byte-literals'; root.mkdir()
    folder = root / 'query'; folder.mkdir(); standalone = root / 'standalone'; standalone.mkdir()
    (folder / 'main.cappu').write_text(driver(), encoding='utf8', newline='\n')
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                        + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf8', newline='\n')
    target = folder / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD])
    copied = standalone / target.name; shutil.copy2(target, copied)
    result.update(c_sha256=digest(target.with_suffix('.c')), binary_sha256=digest(copied))
    for case in fixtures():
        outdir = root / case['id']; outdir.mkdir()
        source = outdir / 'source.cappu'; source.write_bytes(case['source'].encode())
        wire = outdir / 'input.bin'; wire.write_bytes(encode(case)); outputs = []
        row = dict(id=case['id'], status='passed', source_sha256=digest(source), input_sha256=digest(wire))
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            out = recorder.run([*command, '--input', wire, '--fuel', str(case['fuel'])], cwd=standalone,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            outputs.append(check(case, out))
            p = outdir / (mode + '.json'); p.write_bytes(out.encode()); row[mode + '_sha256'] = digest(p)
        require(protocol.exact(outputs[0], outputs[1]), 'VM/native byte observations differ')
        result['mutations'] += negative_controls(case); result['cases'].append(row)
    result.update(status='passed', resource_byte_literals_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', required=True, type=Path); parser.add_argument('--cc')
    parser.add_argument('--output', type=Path); parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    def run(ctx):
        tool = args.cappu.resolve()
        if not tool.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(tool), resource_byte_literals={})
        accept(ctx.recorder, tool, ctx.cc, ctx.report['resource_byte_literals'])
    old = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        output = (args.output or ROOT / 'build/resource-bytes' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(output, args.timeout,
                                 gates=(verify.Gate('resource-byte-literals', run, tools=('cc',)),),
                                 complete_acceptance=False)
    finally:
        if old is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = old
    print('Resource byte literals', report['status'], '(scoped, not user code generation)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

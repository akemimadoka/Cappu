"""Observe complete resource type identities, without claiming flow or layout checks."""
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
from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/model.json'
TOKEN = dict(kind=0, start=0, end=0)
RANGE = dict(start=0, count=0)
TYPE = dict(kind=0, declaration=0, base=0, fields=RANGE, projections=RANGE,
            capabilities=RANGE, copyable=False, discardable=False, opaque=False)
FIELD = dict(name=TOKEN, type_id=0, embedded=False, visibility=0)
PROJECTION = dict(name=TOKEN, path=RANGE)
TABLES = [
    ('types', 't', 'm::Type', 'type_count', 'type_info', 40, TYPE),
    ('declarations', 'd', 'usize', 'declaration_count', 'declaration_type', 12, 0),
    ('fields', 'f', 'm::Field', 'field_count', 'field', 32, FIELD),
    ('uses', 'u', 'usize', 'use_count', 'use_type', 48, 0),
    ('capabilities', 'c', 'usize', 'capability_count', 'capability', 160, 0),
    ('projections', 'p', 'm::Projection', 'projection_count', 'projection', 64, PROJECTION),
    ('paths', 'r', 'usize', 'path_count', 'path_step', 128, 0),
]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def driver():
    token = 'lex::Token{kind:0,start:0,end:0}'
    rg = 'parser::Range{start:0,count:0}'
    zeros = dict(types='m::Type{kind:0,declaration:0,base:0,fields:' + rg + ',projections:' + rg
                 + ',capabilities:' + rg + ',copyable:false,discardable:false,opaque:false}',
                 declarations='0', fields='m::Field{name:' + token + ',type_id:0,embedded:false,visibility:0}',
                 uses='0', capabilities='0', projections='m::Projection{name:' + token + ',path:' + rg + '}', paths='0')
    fields, values, helpers, limits = [], [], [], []
    for name, prefix, ty, count, get, cap, _ in TABLES:
        fields.append(name + ':usize'); values.append(name + ':m::' + count + '(p)')
        limits.append('m::' + count + '(&p)>' + str(cap))
        helpers.append('fn q_' + prefix + '(p:&m::Types,i:usize)->' + ty + '{if i<m::' + count
                       + '(p){return m::' + get + '(p,i);}return ' + zeros[name] + ';}')
        for i in range(cap):
            fields.append(prefix + str(i) + ':' + ty)
            values.append(prefix + str(i) + ':q_' + prefix + '(p,' + str(i) + ')')
    return ('import compiler::resource_model as m;import compiler::source as text;import compiler::lexer as lex;import compiler::parser as parser;'
            + 'type Data = {' + ','.join(fields) + '};type Output = {data:Option<Data>,error:Option<m::Diagnostic>};'
            + ''.join(helpers) + 'fn collect(p:&m::Types)->Data{return Data{' + ','.join(values) + '};}'
            + 'fn failure(code:u8)->Output{return Output{data:None,error:Some(m::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            + 'fn main()->Output{let mut b=vec_new::<u8>();let status=io_read_input(&mut b);if status!=0{return failure(status);}match text::from_bytes(b){Err(_)=>{return failure(254);},Ok(s)=>{match m::analyze(s){Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{if '
            + '||'.join(limits) + '{return failure(253);}return Output{data:Some(collect(&p)),error:None};},}},};}')


def expand(raw):
    require(type(raw) is dict, 'invalid model observation')
    data, keys = {}, set()
    for name, prefix, _, _, _, capacity, zero in TABLES:
        count = raw[name]; keys.add(name)
        require(type(count) is int and 0 <= count <= capacity, 'model observer capacity exceeded')
        rows = []
        for i in range(capacity):
            key = prefix + str(i); keys.add(key)
            if i < count:
                rows.append(raw[key])
            else:
                require(protocol.exact(raw[key], zero), 'nonzero unused model row')
        data[name] = rows
    require(set(raw) == keys, 'wrong model observation keys')
    return data


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'resource-model', 'invalid resource model manifest')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(724, 752)]
            and len({c['name'] for c in cases}) == 28, 'missing resource model cases')
    require(sum('data' in c['expected'] for c in cases) == 20, 'missing resource model success controls')
    return cases


def check(case, output):
    raw = protocol.decode(output); expected = case['expected']
    if 'error' in expected:
        e = expected['error']
        value = dict(data={'None': True}, error={'Some': dict(phase=e['phase'], code=e['code'],
                     position=position(case['source'].encode(), e['byte_offset']))})
        protocol.require_equal(case, raw, protocol.returned(value), 'model_diagnostic_mismatch')
        return None
    value = raw['value']
    require(protocol.exact({**raw, 'value': None}, protocol.returned(None)) and set(value) == {'data', 'error'}
            and protocol.exact(value['error'], {'None': True}) and set(value['data']) == {'Some'}, 'wrong model output protocol')
    data = expand(value['data']['Some'])
    protocol.require_equal(case, data, expected['data'], 'complete_type_table_mismatch')
    return data


def negative_controls(case, data):
    bads = []
    def add(label, mutate):
        bad = copy.deepcopy(data); mutate(bad); bads.append((label, bad))
    add('lost-capability', lambda d: d['capabilities'].__setitem__(0, 0))
    add('incorrect-copy', lambda d: d['types'][11].__setitem__('copyable', True))
    add('incorrect-discard', lambda d: d['types'][9].__setitem__('discardable', True))
    add('wrong-complete-field-type', lambda d: d['fields'][0].__setitem__('type_id', 8))
    add('merged-different-capability-shapes', lambda d: d['declarations'].__setitem__(1, 9))
    add('wrong-base-type', lambda d: d['types'][8].__setitem__('base', 8))
    add('wrong-complete-type-use', lambda d: d['uses'].__setitem__(0, 8))
    add('wrong-projection-owner', lambda d: d['paths'].__setitem__(0, 0))
    add('boolean-is-not-type-id', lambda d: d['fields'][0].__setitem__('type_id', True))
    for label, bad in bads:
        try:
            protocol.require_equal(case, bad, case['expected']['data'], 'negative_model_control')
        except ValueError:
            continue
        raise ValueError('corrupt resource type table passed: ' + label)
    return [label for label, _ in bads]


def accept(recorder, compiler, cc, result, *, cases=None, directory='resource-model', negative_case='C730'):
    result.update(status='incomplete', complete_type_identities=False, function_bodies_verified=False,
                  capability_flow_verified=False, physical_layout_verified=False, cases=[])
    root = recorder.directory / directory; root.mkdir()
    standalone = root / 'standalone'; standalone.mkdir()
    (root / 'main.cappu').write_bytes(driver().encode())
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    copied = standalone / binary.name; shutil.copy2(binary, copied)
    result.update(binary_sha256=digest(copied), c_sha256=digest(binary.with_suffix('.c')))
    for case in fixtures() if cases is None else cases:
        folder = root / case['id']; folder.mkdir()
        source = folder / 'input.cappu'; source.write_bytes(case['source'].encode())
        outputs = []
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            out = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            data = check(case, out); outputs.append(protocol.decode(out))
            if mode == 'native' and case['id'] == negative_case:
                result['negative_controls'] = negative_controls(case, data)
                bad = protocol.decode(out); bad['value']['error']['None'] = 1
                try:
                    check(case, json.dumps(bad))
                except ValueError:
                    result['protocol_controls'] = ['integer-is-not-none-tag']
                else:
                    raise ValueError('integer None tag passed resource type protocol')
        require(protocol.exact(outputs[0], outputs[1]), 'VM/native complete resource types differ')
        result['cases'].append(dict(id=case['id'], status='passed', directory=folder.relative_to(recorder.directory).as_posix(), source_sha256=digest(source)))
    result['owner_controls'] = []
    for name, imports, bad in [
        ('scalar-backend', 'import compiler::c11 as c;', 'fn bad(p:m::Types){let _=c::emit(&p);}'),
        ('aggregate-backend', 'import compiler::c11_aggregate as c;', 'fn bad(p:m::Types){let _=c::emit(&p);}'),
        ('bound-is-not-types', 'import compiler::resource_bind as r;', 'fn bad(p:r::Bound)->m::Types{return p;}'),
    ]:
        folder = root / name; folder.mkdir()
        (folder / 'main.cappu').write_text('import compiler::resource_model as m;' + imports + bad + 'fn main(){}', encoding='utf-8')
        target_manifest = folder / 'cappu.toml'
        target_manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
        target = folder / ('forbidden.exe' if os.name == 'nt' else 'forbidden')
        for cmd in ([compiler, 'check', target_manifest], [compiler, 'build', target_manifest, '-o', target, '--cc', cc, *QUERY_BUILD]):
            output = recorder.run(cmd, expected=1)
            require('E2001' in output and ('Types' in output or 'Program' in output), 'wrong resource model owner rejection')
            require(not target.exists() and not target.with_suffix('.c').exists(), 'resource model owner produced unchecked output')
        result['owner_controls'].append(name)
    # A shared type DAG must stay a graph, even with exponentially many value leaves.
    folder = root / 'shared-dag'; folder.mkdir()
    source = folder / 'input.cappu'
    dag = 'type S0 = {x:i32};' + ''.join(f'type S{i} = {{left:S{i-1},right:S{i-1}}};' for i in range(1, 100)) + 'fn main(){}'
    source.write_bytes(dag.encode())
    compact = ('import compiler::resource_model as m;import compiler::source as text;'
               'type Data = {types:usize,fields:usize,uses:usize,ok:bool};'
               'fn fail()->Data{return Data{types:0,fields:0,uses:0,ok:false};}'
               'fn main()->Data{let mut b=vec_new::<u8>();let _=io_read_input(&mut b);match text::from_bytes(b){Err(_)=>{return fail();},Ok(s)=>{match m::analyze(s){Err(_)=>{return fail();},Ok(p)=>{let mut ok=m::declaration_count(&p)==100;let mut i=0usize;while i<m::declaration_count(&p){let id=m::declaration_type(&p,i);let t=m::type_info(&p,id);if id!=i+7||t.base!=id||t.kind!=1||!t.copyable||!t.discardable||t.opaque||t.capabilities.count!=0{ok=false;}if i==0{if t.fields.count!=1||m::field(&p,t.fields.start).type_id!=1{ok=false;}}else{if t.fields.count!=2||m::field(&p,t.fields.start).type_id!=id-1||m::field(&p,t.fields.start+1).type_id!=id-1{ok=false;}}i=i+1;}return Data{types:m::type_count(&p),fields:m::field_count(&p),uses:m::use_count(&p),ok:ok};},};},};}')
    (folder / 'main.cappu').write_bytes(compact.encode())
    target_manifest = folder / 'cappu.toml'
    target_manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    binary = folder / ('dag.exe' if os.name == 'nt' else 'dag')
    recorder.run([compiler, 'build', target_manifest, '-o', binary, '--cc', cc, *QUERY_BUILD])
    copied_dag = standalone / binary.name; shutil.copy2(binary, copied_dag)
    expected = protocol.returned(dict(types=107, fields=199, uses=199, ok=True))
    for command in ([compiler, 'run', target_manifest], [copied_dag]):
        output = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                              env={**os.environ, 'PATH': ''} if command == [copied_dag] else None)
        require(protocol.exact(protocol.decode(output), expected), 'shared resource type DAG observation differs')
    result['shared_dag'] = dict(status='passed', fuel=50000000, declarations=100, types=107, fields=199,
                                source_sha256=digest(source), binary_sha256=digest(copied_dag), c_sha256=digest(binary.with_suffix('.c')))
    from compiler import verify_reference_model
    result['reference_model'] = {}
    # Reused model suites share a recorder; their nested checks need distinct roots.
    reference_directory = 'reference-model' if directory == 'resource-model' else directory + '-references'
    verify_reference_model.accept(recorder, compiler, cc, result['reference_model'], directory=reference_directory)
    if directory == 'resource-model':
        from compiler import verify_instance_storage, verify_vector_storage
        result['instance_storage'] = {}
        verify_instance_storage.accept(recorder, compiler, cc, result['instance_storage'])
        result['vector_storage'] = {}
        verify_vector_storage.accept(recorder, compiler, cc, result['vector_storage'])
    result.update(status='passed', complete_type_identities=True)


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
        ctx.report.update(compiler_sha256=digest(compiler), resource_model_manifest_sha256=digest(FIXTURES), resource_model={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['resource_model'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/resource-model' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('resource-model', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"Resource model {report['status']} (scoped): {directory / 'report.json'}")
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

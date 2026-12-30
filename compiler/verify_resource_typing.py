"""Verify ordinary resource body types; never count it as capability flow or code generation."""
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
from compiler.verify_query_batch import vm_queries
from compiler.verify_aggregate_typing import NODE, LOCAL, PROJECTION, CONSTRUCTOR, INITIALIZER

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/typing.json'
OVERLAP = ROOT / 'compiler/fixtures/aggregate-layout/typing.json'
TABLES = [
    ('nodes', 'n', 'r::Node', 'node_count', 'node', 64, NODE),
    ('locals', 'l', 'r::Local', 'local_count', 'local', 16, LOCAL),
    ('projections', 'p', 'r::Projection', 'projection_count', 'projection', 16, PROJECTION),
    ('constructors', 'c', 'common::Constructor', 'constructor_count', 'constructor', 16, CONSTRUCTOR),
    ('initializers', 'i', 'common::Initializer', 'initializer_count', 'initializer', 32, INITIALIZER),
    ('paths', 's', 'usize', 'path_count', 'path_step', 128, 0),
    ('origins', 'o', 'usize', 'node_count', 'origin', 64, 0),
]


def require(test, message):
    if not test:
        raise ValueError(message)


def driver(bits=64):
    rg = 'parser::Range{start:0,count:0}'
    zeros = dict(nodes='r::Node{kind:0,type_id:0,operator:0,index:0,scope:0,left:0,right:0,arguments:' + rg + ',start:0,end:0}',
                 locals='r::Local{statement:0,function:0,type_id:0}',
                 projections='r::Projection{node:0,base:0,type_id:0,path:' + rg + '}',
                 constructors='common::Constructor{expression:0,type_id:0,initializers:' + rg + '}',
                 initializers='common::Initializer{syntax:0,field:0,value:0}', paths='0', origins='0')
    fields = ['types:usize', 'bits:u8']; values = ['types:r::type_count(p)', 'bits:r::target_bits(p)']
    helpers, limits = [], []
    for name, prefix, ty, count, get, cap, _ in TABLES:
        fields.append(name + ':usize'); values.append(name + ':r::' + count + '(p)')
        limits.append('r::' + count + '(&p)>' + str(cap))
        helpers.append('fn q_' + prefix + '(p:&r::BodyTypes,i:usize)->' + ty + '{if i<r::' + count
                       + '(p){return r::' + get + '(p,i);}return ' + zeros[name] + ';}')
        for i in range(cap):
            fields.append(prefix + str(i) + ':' + ty)
            values.append(prefix + str(i) + ':q_' + prefix + '(p,' + str(i) + ')')
    return ('import compiler::resource_typed as r;import compiler::source as text;import compiler::parser as parser;import compiler::bind as common;'
            + 'type Data = {' + ','.join(fields) + '};type Output = {data:Option<Data>,error:Option<r::Diagnostic>};'
            + ''.join(helpers) + 'fn collect(p:&r::BodyTypes)->Data{return Data{' + ','.join(values) + '};}'
            + 'fn failure(code:u8)->Output{return Output{data:None,error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            + 'fn main()->Output{let mut b=vec_new::<u8>();let status=io_read_input(&mut b);if status!=0{return failure(status);}match text::from_bytes(b){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s,'
            + str(bits) + '){Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{if '
            + '||'.join(limits) + '{return failure(253);}return Output{data:Some(collect(&p)),error:None};},}},};}')


def expand(raw):
    data = dict(types=raw['types'], bits=raw['bits']); keys = {'types', 'bits'}
    require(type(data['types']) is int and data['types'] >= 7 and type(data['bits']) is int and data['bits'] == 64,
            'invalid body type observation metadata')
    for name, prefix, _, _, _, capacity, zero in TABLES:
        count = raw[name]; keys.add(name)
        require(type(count) is int and 0 <= count <= capacity, 'body type observer capacity exceeded')
        rows = []
        for i in range(capacity):
            key = prefix + str(i); keys.add(key)
            if i < count:
                rows.append(raw[key])
            else:
                require(protocol.exact(raw[key], zero), 'nonzero unused body type row')
        data[name] = rows
    require(set(raw) == keys, 'wrong body type observation keys')
    return data


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1 and data.get('component') == 'resource-typing'
            and data.get('scope') == 'types-only', 'invalid resource typing manifest')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in (*range(752, 785), 1259)]
            and len({c['name'] for c in cases}) == 34, 'missing resource typing cases')
    require(sum('data' in c['expected'] for c in cases) == 13, 'incomplete body type controls')
    return cases


def check(case, output):
    raw = protocol.decode(output); expected = case['expected']
    if 'error' in expected:
        e = expected['error']
        value = dict(data={'None': True}, error={'Some': dict(phase=e['phase'], code=e['code'],
                     position=position(case['source'].encode(), e['byte_offset']))})
        protocol.require_equal(case, raw, protocol.returned(value), 'resource_type_diagnostic_mismatch')
        return None
    value = raw['value']
    require(protocol.exact({**raw, 'value': None}, protocol.returned(None)) and set(value) == {'data', 'error'}
            and protocol.exact(value['error'], {'None': True}) and set(value['data']) == {'Some'}, 'wrong body type output protocol')
    data = expand(value['data']['Some'])
    protocol.require_equal(case, data, expected['data'], 'resource_body_type_table_mismatch')
    return data


def negative_controls(case, data):
    changes = []
    def add(label, mutate):
        bad = copy.deepcopy(data); mutate(bad); changes.append((label, bad))
    add('wrong-resolved-type', lambda d: d['nodes'][-1].__setitem__('type_id', 999))
    add('wrong-node-span', lambda d: d['nodes'][0].__setitem__('start', d['nodes'][0]['start'] + 1))
    add('wrong-scope', lambda d: d['nodes'][0].__setitem__('scope', 999))
    add('wrong-origin', lambda d: d['origins'].__setitem__(0, 999))
    add('wrong-target-bits', lambda d: d.__setitem__('bits', 32))
    add('boolean-is-not-type-id', lambda d: d['nodes'][-1].__setitem__('type_id', True))
    if data['initializers']:
        add('wrong-canonical-field', lambda d: d['initializers'][0].__setitem__('field', 999))
        add('wrong-constructor-type', lambda d: d['constructors'][0].__setitem__('type_id', 999))
    if data['projections']:
        add('wrong-real-path', lambda d: d['paths'].__setitem__(0, 999))
        add('wrong-projection-owner', lambda d: d['projections'][0].__setitem__('base', 999))
    for label, bad in changes:
        try:
            protocol.require_equal(case, bad, case['expected']['data'], 'negative_body_type_control')
        except ValueError:
            continue
        raise ValueError('corrupt body type table passed: ' + label)
    return [label for label, _ in changes]


def check_overlap(case, output):
    if 'error' in case['expected']:
        copied = copy.deepcopy(case); old = copied['expected']['error']
        old['phase'] = {1: 3, 2: 5}[old['phase']]
        check(copied, output)
        return
    # These pre-existing independent fixtures freeze semantic node types,
    # lexical local types and real paths, rather than the new full raw tables.
    raw = protocol.decode(output); value = raw['value']
    require(protocol.exact({**raw, 'value': None}, protocol.returned(None)) and set(value) == {'data', 'error'}
            and protocol.exact(value['error'], {'None': True}) and set(value['data']) == {'Some'}, 'wrong overlap type protocol')
    data = expand(value['data']['Some']); e = case['expected']
    actual = dict(nodes=[dict(kind=n['kind'], type_id=n['type_id']) for n in data['nodes']],
                  locals=[v['type_id'] for v in data['locals']], projections=[])
    for p in data['projections']:
        rg = p['path']; require(type(rg['start']) is int and type(rg['count']) is int
                               and 0 <= rg['start'] <= rg['start'] + rg['count'] <= len(data['paths']), 'invalid overlap projection path')
        actual['projections'].append(dict(node=p['node'], base=p['base'], type_id=p['type_id'],
                                         path=data['paths'][rg['start']:rg['start'] + rg['count']]))
    # The pre-existing aggregate oracle specifies projections by node order,
    # independent of the solver's readiness order (as its original verifier).
    actual['projections'].sort(key=lambda p: p['node'])
    protocol.require_equal(case, actual, e, 'ordinary_type_overlap_mismatch')


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', ordinary_body_types_verified=False, capability_flow_verified=False,
                  cleanup_verified=False, physical_layout_verified=False, cases=[], overlap=[])
    root = recorder.directory / 'resource-typing'; root.mkdir()
    standalone = root / 'standalone'; standalone.mkdir()
    programs = {}
    for bits in (64, 32):
        folder = root / f'query{bits}'; folder.mkdir()
        (folder / 'main.cappu').write_bytes(driver(bits).encode()); manifest = folder / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
        target = folder / ('query.exe' if os.name == 'nt' else 'query')
        recorder.run([compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD])
        copied = standalone / (f'query{bits}.exe' if os.name == 'nt' else f'query{bits}')
        shutil.copy2(target, copied); programs[bits] = (manifest, copied)
        result[f'query{bits}'] = dict(c_sha256=digest(target.with_suffix('.c')), binary_sha256=digest(copied))
    own = fixtures(); own_ids = {c['id'] for c in own}
    prepared = []
    for case in [*own, *protocol.decode(OVERLAP.read_text(encoding='utf-8'))['cases']]:
        is_new = case['id'] in own_ids; folder = root / case['id']; folder.mkdir()
        source = folder / 'input.cappu'; source.write_bytes(case['source'].encode())
        prepared.append((case, is_new, folder, source))
    vm_outputs = {}
    for bits, (manifest, _) in programs.items():
        group = [entry for entry in prepared if entry[0]['bits'] == bits]
        outputs = vm_queries(recorder, compiler, manifest, standalone,
                              [['--input', source, '--fuel', '50000000'] for _, _, _, source in group])
        for (case, _, _, _), output in zip(group, outputs):
            vm_outputs[case['id']] = output
    for case, is_new, folder, source in prepared:
        manifest, copied = programs[case['bits']]; outputs = []
        for mode in ('vm', 'native'):
            cmd = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            out = vm_outputs[case['id']] if mode == 'vm' else recorder.run(
                [*cmd, '--input', source, '--fuel', '50000000'], cwd=standalone,
                env={**os.environ, 'PATH': ''})
            data = check(case, out) if is_new else check_overlap(case, out)
            outputs.append(protocol.decode(out))
            if mode == 'native' and case['id'] in {'C754', 'C757', 'C758'}:
                result.setdefault('negative_controls', []).extend(negative_controls(case, data))
                bad = protocol.decode(out); bad['value']['error']['None'] = 1
                try:
                    check(case, json.dumps(bad))
                except ValueError:
                    result.setdefault('protocol_controls', []).append(case['id'] + '-integer-none-tag')
                else:
                    raise ValueError('integer None tag passed resource body type protocol')
        require(protocol.exact(outputs[0], outputs[1]), 'VM/native body types differ')
        result['cases' if is_new else 'overlap'].append(dict(id=case['id'], status='passed', directory=folder.relative_to(recorder.directory).as_posix(), source_sha256=digest(source)))
    result['owner_controls'] = []
    for name, imports, bad in [
        ('scalar-backend', 'import compiler::c11 as c;', 'fn bad(p:r::BodyTypes){let _=c::emit(&p);}'),
        ('aggregate-backend', 'import compiler::c11_aggregate as c;', 'fn bad(p:r::BodyTypes){let _=c::emit(&p);}'),
        ('model-is-not-body-types', 'import compiler::resource_model as m;', 'fn bad(p:m::Types)->r::BodyTypes{return p;}'),
    ]:
        folder = root / name; folder.mkdir()
        (folder / 'main.cappu').write_text('import compiler::resource_typed as r;' + imports + bad + 'fn main(){}', encoding='utf-8')
        manifest = folder / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
        target = folder / ('forbidden.exe' if os.name == 'nt' else 'forbidden')
        for cmd in ([compiler, 'check', manifest], [compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD]):
            out = recorder.run(cmd, expected=1)
            require('E2001' in out and ('BodyTypes' in out or 'Program' in out), 'wrong body type owner rejection')
            require(not target.exists() and not target.with_suffix('.c').exists(), 'body type owner emitted unchecked output')
        result['owner_controls'].append(name)
    from compiler import verify_resource_bytes
    result['byte_literals'] = {}
    verify_resource_bytes.accept(recorder, compiler, cc, result['byte_literals'])
    result.update(status='passed', ordinary_body_types_verified=True)
    from compiler import verify_named_match_types
    result['named_match_types'] = {}
    verify_named_match_types.accept(recorder, compiler, cc, result['named_match_types'])
    from compiler import verify_copy_destructor
    result['copy_destructor'] = {}
    verify_copy_destructor.accept(recorder, compiler, cc, result['copy_destructor'])
    from compiler import verify_reference_body
    result['reference_body'] = {}
    verify_reference_body.accept(recorder, compiler, cc, result['reference_body'])
    from compiler import verify_reference_paths
    result['reference_paths'] = {}
    verify_reference_paths.accept(recorder, compiler, cc, result['reference_paths'])

    from compiler import verify_reference_calls
    result['reference_calls'] = {}
    verify_reference_calls.accept(recorder, compiler, cc, result['reference_calls'])
    from compiler import verify_reference_prepared
    result['reference_prepared'] = {}
    verify_reference_prepared.accept(recorder, compiler, cc, result['reference_prepared'])
    from compiler import verify_reference_checked
    result['reference_checked'] = {}
    verify_reference_checked.accept(recorder, compiler, cc, result['reference_checked'])
    from compiler import verify_generic_syntax
    result['generic_syntax'] = {}
    verify_generic_syntax.accept(recorder, compiler, cc, result['generic_syntax'])
    from compiler import verify_generic_definitions
    result['generic_definitions'] = {}
    verify_generic_definitions.accept(recorder, compiler, cc, result['generic_definitions'])
    from compiler import verify_generic_instances
    result['generic_instances'] = {}
    verify_generic_instances.accept(recorder, compiler, cc, result['generic_instances'])
    from compiler import verify_vector_typing
    result['vector_typing'] = {}
    verify_vector_typing.accept(recorder, compiler, cc, result['vector_typing'])
    from compiler import verify_type_names
    result['type_names'] = {}
    verify_type_names.accept(recorder, compiler, cc, result['type_names'])
    from compiler import verify_type_properties
    result['type_properties'] = {}
    verify_type_properties.accept(recorder, compiler, cc, result['type_properties'])
    from compiler import verify_type_instances
    result['type_instances'] = {}
    verify_type_instances.accept(recorder, compiler, cc, result['type_instances'])
    from compiler import verify_type_layout
    result['type_layout'] = {}
    verify_type_layout.accept(recorder, compiler, cc, result['type_layout'])
    from compiler import verify_type_constructors
    result['type_constructors'] = {}
    verify_type_constructors.accept(recorder, compiler, cc, result['type_constructors'])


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
        ctx.report.update(compiler_sha256=digest(compiler), resource_typing_manifest_sha256=digest(FIXTURES),
                          ordinary_overlap_manifest_sha256=digest(OVERLAP), resource_typing={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['resource_typing'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/resource-typing' / uuid.uuid4().hex).resolve()
        r = verify.run_gates(directory, args.timeout, gates=(verify.Gate('resource-typing', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"Resource typing {r['status']} (scoped): {directory / 'report.json'}")
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[r['status']]


if __name__ == '__main__':
    raise SystemExit(main())

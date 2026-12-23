"""Observe resolved resource signatures, without claiming body or codegen checks."""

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
from compiler.verify_lexer import digest, position, COMPILER_MANIFEST, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/signatures.json'


def require(value, message):
    if not value:
        raise ValueError(message)


TOKEN = dict(kind=0, start=0, end=0)
RANGE = dict(start=0, count=0)
TABLES = [
    ('concepts', 'c', 'lex::Token', 'concept_count', 'concept_name', 8, TOKEN),
    ('declarations', 'd', 'parser::Aggregate', 'declaration_count', 'declaration', 8, dict(kind=0, name=TOKEN, fields=RANGE, copy={'None': True}, type_parameters=RANGE)),
    ('uses', 'u', 'r::TypeUse', 'use_count', 'type_use', 16, dict(name=TOKEN, kind=0, index=0, capabilities=RANGE)),
    ('capabilities', 'k', 'r::Capability', 'capability_count', 'capability', 32, dict(concept_id=0, consumed=False, operator=TOKEN, name=TOKEN)),
    ('parameters', 'p', 'r::Parameter', 'parameter_count', 'parameter', 16, dict(name=TOKEN, type_use=0)),
    ('functions', 'f', 'r::Function', 'function_count', 'function', 8, dict(name=TOKEN, parameters=RANGE, result_use={'None': True}, body=0, external=False)),
    ('fields', 'v', 'usize', 'field_count', 'field_type_use', 16, 0),
    ('annotations', 'a', 'r::Annotation', 'annotation_count', 'annotation', 16, dict(statement=0, type_use=0)),
]


def driver():
    token = 'lex::Token{kind:0,start:0,end:0}'
    span = 'parser::Range{start:0,count:0}'
    zeros = dict(concepts=token, declarations='parser::Aggregate{kind:0,name:'+token+',fields:'+span+',copy:None,type_parameters:'+span+'}',
                 uses='r::TypeUse{name:'+token+',kind:0,index:0,capabilities:'+span+'}',
                 capabilities='r::Capability{concept_id:0,consumed:false,operator:'+token+',name:'+token+'}',
                 parameters='r::Parameter{name:'+token+',type_use:0}',
                 functions='r::Function{name:'+token+',parameters:'+span+',result_use:None,body:0,external:false}',
                 fields='0', annotations='r::Annotation{statement:0,type_use:0}')
    fields, values, helpers, limits = [], [], [], []
    for name, prefix, ty, count, get, cap, _ in TABLES:
        fields.append(name+':usize'); values.append(name+':r::'+count+'(p)')
        limits.append('r::'+count+'(&p)>'+str(cap))
        helpers.append('fn q_'+prefix+'(p:&r::Signatures,i:usize)->'+ty+'{if i<r::'+count+'(p){return r::'+get+'(p,i);}return '+zeros[name]+';}')
        for i in range(cap):
            fields.append(prefix+str(i)+':'+ty); values.append(prefix+str(i)+':q_'+prefix+'(p,'+str(i)+')')
    return ('import compiler::resource_types as r;import compiler::parser as parser;import compiler::lexer as lex;import compiler::source as text;'
            + 'type Data = {'+','.join(fields)+'};type Output = {data:Option<Data>,error:Option<r::Diagnostic>};'
            + ''.join(helpers)+'fn collect(p:&r::Signatures)->Data{return Data{'+','.join(values)+'};}'
            + 'fn failure(code:u8)->Output{return Output{data:None,error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            + 'fn main()->Output{let mut b=vec_new::<u8>();let status=io_read_input(&mut b);if status!=0{return failure(status);}match text::from_bytes(b){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s){Err(e)=>{return Output{data:None,error:Some(e)};},Ok(p)=>{if '
            + '||'.join(limits)+'{return failure(253);}return Output{data:Some(collect(&p)),error:None};},}},};}')


def expand(raw):
    data, keys = {}, set()
    for name, prefix, _, _, _, cap, zero in TABLES:
        count = raw[name]; keys.add(name)
        require(type(count) is int and 0 <= count <= cap, 'observer capacity exceeded')
        rows = []
        for i in range(cap):
            key = prefix+str(i); keys.add(key)
            if i < count: rows.append(raw[key])
            else: require(protocol.exact(raw[key], zero), 'nonzero unused observer row')
        data[name] = rows
    require(set(raw) == keys, 'wrong observer keys')
    for decl in data['declarations']:
        require(protocol.exact(decl.get('type_parameters'), RANGE), 'unexpected aggregate type parameters')
    return data


def fixtures():
    d = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(d.get('schema')) is int and d['schema'] == 1 and d.get('component') == 'resource-signatures', 'wrong signature fixture schema')
    cases = d['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(647, 678)], 'missing signature case')
    require(len({c['name'] for c in cases}) == len(cases), 'duplicate signature case name')
    require(sum('data' in c['expected'] for c in cases) == 8, 'incomplete signature coverage')
    return cases


def normalize(data, source):
    def token(t):
        require(set(t) == {'kind', 'start', 'end'} and all(type(v) is int for v in t.values())
                and t['kind'] == 1 and 0 <= t['start'] < t['end'] <= len(source), 'invalid name token')
        return dict(name=source[t['start']:t['end']].decode('ascii'), byte_offset=t['start'])
    def integer(v, limit):
        require(type(v) is int and 0 <= v < limit, 'invalid signature reference')
        return v
    def span(r, limit):
        require(set(r) == {'start', 'count'} and all(type(v) is int and v >= 0 for v in r.values())
                and r['start'] <= r['start'] + r['count'] <= limit, 'invalid signature range')
        return list(range(r['start'], r['start'] + r['count']))
    require(set(data) == {'concepts', 'declarations', 'uses', 'capabilities', 'parameters', 'functions', 'fields', 'annotations'}
            and all(type(v) is list for v in data.values()), 'invalid signature tables')
    concepts = [token(c) for c in data['concepts']]
    declarations = []
    for d in data['declarations']:
        require(type(d['kind']) is int and d['kind'] in (1, 2), 'invalid declaration kind')
        require(set(d['fields']) == {'start', 'count'} and all(type(v) is int and v >= 0 for v in d['fields'].values()), 'invalid field range')
        declarations.append(dict(**token(d['name']), kind=d['kind'], fields=d['fields']))
    seen_caps, seen_sites, uses = set(), set(), []
    for u in data['uses']:
        t = token(u['name'])
        require(t['byte_offset'] not in seen_sites, 'duplicate type occurrence')
        seen_sites.add(t['byte_offset'])
        require(type(u['kind']) is int and u['kind'] in (0, 1, 2), 'invalid type kind')
        if u['kind'] == 0:
            require(type(u['index']) is int and ['void', 'i32', 'bool', 'u8', 'u32', 'usize'][integer(u['index'], 6)] == t['name'], 'wrong builtin type')
        else:
            d = declarations[integer(u['index'], len(declarations))]
            require(d['kind'] == u['kind'] and d['name'] == t['name'], 'wrong declaration identity')
        modifiers = []
        for i in span(u['capabilities'], len(data['capabilities'])):
            require(i not in seen_caps, 'reused capability occurrence')
            seen_caps.add(i)
            c = data['capabilities'][i]
            name = token(c['name'])
            require(type(c['consumed']) is bool, 'invalid consume flag')
            concept_id = integer(c['concept_id'], len(concepts))
            require(name['name'] == concepts[concept_id]['name'], 'wrong capability identity')
            op = c['operator']
            require(set(op) == {'kind', 'start', 'end'} and all(type(v) is int for v in op.values())
                    and op['kind'] == 3 and 0 <= op['start'] < op['end'] <= len(source)
                    and source[op['start']:op['end']] == (b'~' if c['consumed'] else b'+'), 'wrong capability operator')
            modifiers.append(dict(name=name['name'], concept_id=concept_id, consumed=c['consumed'], operator_byte=op['start'], name_byte=name['byte_offset']))
        uses.append(dict(**t, kind=u['kind'], index=u['index'], capabilities=modifiers))
    require(len(seen_caps) == len(data['capabilities']), 'unreferenced capability')
    parameters = [dict(**token(p['name']), type_use=integer(p['type_use'], len(uses))) for p in data['parameters']]
    functions, seen_params, seen_uses = [], set(), set()
    for f in data['functions']:
        require(type(f['external']) is bool and type(f['body']) is int and f['body'] >= 0, 'invalid function flags')
        params = span(f['parameters'], len(parameters))
        for i in params:
            require(i not in seen_params, 'reused parameter')
            seen_params.add(i); seen_uses.add(parameters[i]['type_use'])
        result = f['result_use']
        if set(result) == {'None'}:
            require(result['None'] is True, 'invalid absent result'); result = None
        else:
            require(set(result) == {'Some'}, 'invalid result type')
            result = integer(result['Some'], len(uses)); seen_uses.add(result)
        functions.append(dict(**token(f['name']), parameters=params, result_use=result, body=f['body'], external=f['external']))
    fields = [integer(i, len(uses)) for i in data['fields']]
    seen_uses.update(fields)
    annotations = []
    for a in data['annotations']:
        require(type(a['statement']) is int and a['statement'] >= 0, 'invalid annotation statement')
        u = integer(a['type_use'], len(uses)); seen_uses.add(u)
        annotations.append(dict(statement=a['statement'], type_use=u))
    require(len(seen_params) == len(parameters) and len(seen_uses) == len(uses), 'unreferenced signature rows')
    return dict(concepts=concepts, declarations=declarations, uses=uses, parameters=parameters, functions=functions, fields=fields, annotations=annotations)


def check(case, output):
    raw = protocol.decode(output)
    expected = case['expected']
    if 'error' in expected:
        e = expected['error']
        protocol.require_equal(case, raw, protocol.returned(dict(data={'None': True}, error={'Some': dict(phase=e['phase'], code=e['code'], position=position(case['source'].encode(), e['byte_offset']))})), 'signature_diagnostic_mismatch')
        return None
    value = raw['value']
    require(protocol.exact({**raw, 'value': None}, protocol.returned(None)) and set(value) == {'data', 'error'}
            and protocol.exact(value['error'], {'None': True}) and set(value['data']) == {'Some'}, 'wrong signature result protocol')
    data = expand(value['data']['Some'])
    protocol.require_equal(case, normalize(data, case['source'].encode()), expected['data'], 'signature_table_mismatch')
    return data


def negative_controls(case, data):
    bads = []
    b = copy.deepcopy(data); b['capabilities'][0]['consumed'] = not b['capabilities'][0]['consumed']; bads.append(b)
    b = copy.deepcopy(data); b['capabilities'][0]['concept_id'] = 999; bads.append(b)
    b = copy.deepcopy(data); b['uses'][0]['capabilities']['count'] = 0; bads.append(b)
    b = copy.deepcopy(data); b['functions'][0]['external'] = False; bads.append(b)
    b = copy.deepcopy(data); b['parameters'][0]['type_use'] = 999; bads.append(b)
    b = copy.deepcopy(data); b['capabilities'][1]['name'] = copy.deepcopy(b['capabilities'][2]['name']); bads.append(b)
    for b in bads:
        try:
            protocol.require_equal(case, normalize(b, case['source'].encode()), case['expected']['data'], 'mutation_mismatch')
        except (ValueError, IndexError):
            continue
        raise ValueError('corrupt signature table passed')
    return len(bads)


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', signature_names_verified=False, function_bodies_verified=False, cases=[])
    root = recorder.directory / 'resource-signatures'; root.mkdir()
    standalone = root / 'standalone'; standalone.mkdir()
    source_driver = root / 'main.cappu'; source_driver.write_bytes(driver().encode())
    manifest = root / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf-8')
    binary = root / ('query.exe' if os.name == 'nt' else 'query')
    recorder.run([compiler, 'build', manifest, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
    copied = standalone / binary.name; shutil.copy2(binary, copied)
    result.update(binary_sha256=digest(copied), c_sha256=digest(binary.with_suffix('.c')))
    for case in fixtures():
        folder = root / case['id']; folder.mkdir()
        source = folder / 'input.cappu'; source.write_bytes(case['source'].encode())
        outputs = []
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [copied]
            out = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            data = check(case, out); outputs.append(protocol.decode(out))
            if case['id'] == 'C648' and mode == 'native':
                result['negative_controls'] = negative_controls(case, data)
                bad = protocol.decode(out)
                bad['value']['error']['None'] = 1
                try:
                    check(case, json.dumps(bad))
                except ValueError:
                    result['protocol_controls'] = ['integer-is-not-none-tag']
                else:
                    raise ValueError('integer None tag passed the signature protocol')
        require(protocol.exact(outputs[0], outputs[1]), 'VM/native signatures differ')
        result['cases'].append(dict(id=case['id'], status='passed', source_sha256=digest(source), directory=folder.relative_to(recorder.directory).as_posix()))
    result['owner_controls'] = []
    for name, imports, bad in [
        ('scalar-backend', 'import compiler::c11 as c;', 'fn bad(p:r::Signatures){let _=c::emit(&p);}'),
        ('aggregate-backend', 'import compiler::c11_aggregate as c;', 'fn bad(p:r::Signatures){let _=c::emit(&p);}'),
        ('parser-is-not-signatures', 'import compiler::parser as parser;', 'fn bad(p:parser::Ast)->r::Signatures{return p;}'),
    ]:
        folder = root / name; folder.mkdir()
        (folder / 'main.cappu').write_text('import compiler::resource_types as r;' + imports + bad + 'fn main(){}', encoding='utf-8')
        manifest = folder / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n', encoding='utf-8')
        target = folder / ('forbidden.exe' if os.name == 'nt' else 'forbidden')
        for command in ([compiler, 'check', manifest], [compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD]):
            out = recorder.run(command, expected=1)
            require('E2001' in out and ('Signatures' in out or 'Program' in out), 'wrong owner rejection')
            require(not target.exists() and not target.with_suffix('.c').exists(), 'unchecked owner generated output')
        result['owner_controls'].append(name)
    # More than one machine word of capabilities, observed without truncating
    # the production tables to the query driver's small fixed capacity.
    folder = root / 'wide-capabilities'; folder.mkdir()
    wide = ''.join(f'linear concept C{i}{{}}' for i in range(70)) + 'class Ticket{}extern fn phase(t:Ticket ~C0'
    wide += ''.join(f' +C{i}' for i in range(1, 70)) + ')->Ticket' + ''.join(f' +C{i}' for i in range(1, 70)) + ';fn main(){}'
    source = folder / 'input.cappu'; source.write_bytes(wide.encode())
    compact = ('import compiler::resource_types as r;import compiler::source as text;'
               'type Data = {concepts:usize,uses:usize,caps:usize,first:usize,last:usize,consumed:usize};'
               'fn main()->Data{let mut b=vec_new::<u8>();let _=io_read_input(&mut b);match text::from_bytes(b){Err(_)=>{return Data{concepts:0,uses:0,caps:0,first:0,last:0,consumed:0};},Ok(s)=>{match r::analyze(s){Err(_)=>{return Data{concepts:0,uses:0,caps:0,first:0,last:0,consumed:0};},Ok(p)=>{let mut n=0usize;let mut i=0usize;while i<r::capability_count(&p){if r::capability(&p,i).consumed{n=n+1;}i=i+1;}return Data{concepts:r::concept_count(&p),uses:r::use_count(&p),caps:r::capability_count(&p),first:r::capability(&p,0).concept_id,last:r::capability(&p,138).concept_id,consumed:n};},};},};}')
    (folder / 'main.cappu').write_bytes(compact.encode())
    manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n', encoding='utf-8')
    target = folder / ('wide.exe' if os.name == 'nt' else 'wide')
    recorder.run([compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD])
    copied_wide = standalone / target.name; shutil.copy2(target, copied_wide)
    expected = protocol.returned(dict(concepts=70, uses=2, caps=139, first=0, last=69, consumed=1))
    for command in ([compiler, 'run', manifest], [copied_wide]):
        out = recorder.run([*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                           env={**os.environ, 'PATH': ''} if command == [copied_wide] else None)
        require(protocol.exact(protocol.decode(out), expected), 'wide capability identities differ')
    result['wide_capabilities'] = dict(status='passed', concepts=70, capabilities=139, source_sha256=digest(source),
                                     binary_sha256=digest(copied_wide), c_sha256=digest(target.with_suffix('.c')))
    from compiler import verify_tagged_declarations
    result['tagged_declarations'] = {}
    verify_tagged_declarations.accept(recorder, compiler, cc, result['tagged_declarations'])
    from compiler import verify_tagged_runtime
    result['tagged_runtime'] = {}
    verify_tagged_runtime.accept(recorder, compiler, cc, result['tagged_runtime'])
    from compiler import verify_reference_signatures
    result['reference_signatures'] = {}
    verify_reference_signatures.accept(recorder, compiler, cc, result['reference_signatures'])
    result.update(status='passed', signature_names_verified=True)


def main(argv=None):
    import verify
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cappu', required=True, type=Path); p.add_argument('--cc'); p.add_argument('--output', type=Path)
    p.add_argument('--timeout', type=float, default=600); args = p.parse_args(argv)
    if args.timeout <= 0: p.error('--timeout must be positive')
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file(): raise verify.Failure('tool_missing', 'stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), signatures_manifest_sha256=digest(FIXTURES), resource_signatures={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['resource_signatures'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None: os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/resource-signatures' / uuid.uuid4().hex).resolve()
        r = verify.run_gates(directory, args.timeout, gates=(verify.Gate('resource-signatures', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None: os.environ.pop('CC', None)
        else: os.environ['CC'] = previous
    print(f"Resource signatures {r['status']} (scoped): {directory / 'report.json'}")
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[r['status']]


if __name__ == '__main__':
    raise SystemExit(main())

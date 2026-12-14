"""Reference source paths only; no alias, permission, initialization or execution proof."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil

from compiler import verify_scalar_reference as protocol
from compiler.verify_lexer import COMPILER_MANIFEST, QUERY_BUILD, digest
from compiler.verify_query_batch import vm_queries

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/paths.json'
ZERO_PLACE = dict(root=0, local=False, function=0, mode=0, type_id=0, path=dict(start=0, count=0))
ZERO_VALUE = dict(view={'None': True}, place={'None': True})
TABLES = [('places', 'p', 'r::Place', 'place_count', 'place', 8, ZERO_PLACE),
          ('values', 'v', 'r::Value', 'value_count', 'value', 16, ZERO_VALUE),
          ('paths', 's', 'usize', 'path_count', 'path_step', 32, 0)]


def require(ok, message):
    if not ok:
        raise protocol.ReferenceFailure('reference_paths_mismatch', message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('scope') == 'reference-source-paths-only', 'wrong reference path scope')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in (*range(4880, 4892), *range(4900, 4905))], 'missing reference path cases')
    for c in cases:
        require(hashlib.sha256(c['source'].encode()).hexdigest() == c['source_sha256'], 'frozen source changed')
    return cases


def driver(explicit=False):
    fields, values, helpers, limits = [], [], [], []
    zeros = dict(places='r::Place{root:0,local:false,function:0,mode:0,type_id:0,path:parser::Range{start:0,count:0}}',
                 values='r::Value{view:None,place:None}', paths='0')
    for name, prefix, ty, count, get, cap, _ in TABLES:
        fields.append(name + ':usize'); values.append(name + ':r::' + count + '(p)')
        limits.append('r::' + count + '(&p)>' + str(cap))
        helpers.append('fn q_' + prefix + '(p:&r::Paths,i:usize)->' + ty + '{if i<r::' + count + '(p){return r::' + get + '(p,i);}return ' + zeros[name] + ';}')
        for i in range(cap):
            fields.append(prefix + str(i) + ':' + ty)
            values.append(prefix + str(i) + ':q_' + prefix + '(p,' + str(i) + ')')
    read = 'return r::analyze(s,64);'
    if explicit:
        read = ('match t::analyze_reference_types(s,64){Err(e)=>{return result::err::<r::Paths,r::Diagnostic>(r::Diagnostic{phase:e.phase,code:e.code,position:e.position});},'
                'Ok(body)=>{return r::resolve(body);},};')
    return ('import compiler::reference_paths as r;import compiler::resource_typed as t;import compiler::source as text;import compiler::parser as parser;import std::result as result;'
            'type Data = {' + ','.join(fields) + '};type Output = {data:Option<Data>,error:Option<r::Diagnostic>};'
            + ''.join(helpers) + 'fn collect(p:&r::Paths)->Data{return Data{' + ','.join(values) + '};}'
            'fn read(s:text::Source)->result::Result<r::Paths,r::Diagnostic>{' + read + '}'
            'fn failure()->Output{return Output{data:None,error:Some(r::Diagnostic{phase:255,code:255,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            'fn main()->Output{let mut b=vec_new::<u8>();if io_read_input(&mut b)!=0{return failure();}'
            'match text::from_bytes(b){Err(_)=>{return failure();},Ok(s)=>{match read(s){Err(e)=>{return Output{data:None,error:Some(e)};},'
            'Ok(p)=>{if ' + '||'.join(limits) + '{return failure();}return Output{data:Some(collect(&p)),error:None};},}},};}')


def check(case, output):
    raw = protocol.decode(output)
    if 'error' in case['expected']:
        expected = dict(data={'None': True}, error={'Some': case['expected']['error']})
        require(protocol.exact(raw, protocol.returned(expected)), 'wrong reference path rejection')
        return
    value = raw['value']
    require(protocol.exact({**raw, 'value': None}, protocol.returned(None)) and set(value) == {'data', 'error'}
            and protocol.exact(value['error'], {'None': True}) and set(value['data']) == {'Some'}, 'wrong reference path protocol')
    data = value['data']['Some']; keys = set(); tables = {}
    for name, prefix, _, _, _, cap, zero in TABLES:
        count = data[name]; keys.add(name)
        require(type(count) is int and 0 <= count <= cap, 'reference query capacity exceeded')
        tables[name] = []
        for i in range(cap):
            key = prefix + str(i); keys.add(key)
            if i < count:
                tables[name].append(data[key])
            else:
                require(protocol.exact(data[key], zero), 'nonzero reference query padding')
    require(set(data) == keys, 'wrong reference query fields')
    require(protocol.exact(tables['paths'], [step for p in case['expected']['places'] for step in p['path']]),
            'wrong or unreferenced complete path steps')
    places = []
    for p in tables['places']:
        require(set(p) == set(ZERO_PLACE) and type(p['local']) is bool and all(type(p[k]) is int and p[k] >= 0 for k in ('root', 'function', 'mode', 'type_id')), 'invalid source place')
        path = p['path']; require(set(path) == {'start', 'count'} and all(type(v) is int and v >= 0 for v in path.values())
                                 and path['start'] + path['count'] <= len(tables['paths']), 'path outside source owner')
        places.append({**p, 'path': tables['paths'][path['start']:path['start'] + path['count']]})
    values = []
    for value in tables['values']:
        require(set(value) == {'view', 'place'}, 'invalid value sources')
        row = []
        for key in ('view', 'place'):
            option = value[key]
            if protocol.exact(option, {'None': True}):
                row.append(None)
            else:
                require(set(option) == {'Some'} and type(option['Some']) is int and 0 <= option['Some'] < len(places), 'invalid source place index')
                row.append(option['Some'])
        values.append(row)
    require(protocol.exact(dict(places=places, values=values), case['expected']), f"{case['id']}: wrong reference origin, view or real path")


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', reference_sources_verified=False, reference_borrowing_verified=False, cases=[], owner_controls=[])
    root = recorder.directory / 'reference-paths'; root.mkdir()
    standalone = root / 'standalone'; standalone.mkdir()
    programs = {}
    def manifest(folder, source):
        folder.mkdir(); (folder / 'main.cappu').write_text(source, encoding='utf-8')
        path = folder / 'cappu.toml'
        path.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix())
                        + '\nstd=' + json.dumps((ROOT / 'stdlib/cappu.toml').as_posix()) + '\n', encoding='utf-8')
        return path
    for name, explicit in [('direct', False), ('explicit', True)]:
        folder = root / name; path = manifest(folder, driver(explicit))
        binary = folder / ('query.exe' if os.name == 'nt' else 'query')
        recorder.run([compiler, 'build', path, '-o', binary, '--cc', cc, *QUERY_BUILD], kind='native_build_failure')
        copied = standalone / (name + binary.suffix); shutil.copy2(binary, copied)
        programs[name] = (path, copied)
    prepared = []
    for case in fixtures():
        source = root / (case['id'] + '.cappu'); source.write_bytes(case['source'].encode())
        prepared.append((case, source))
    queries = [['--input', source, '--fuel', '50000000'] for _, source in prepared]
    vm_outputs = {name: vm_queries(recorder, compiler, path, standalone, queries)
                  for name, (path, _) in programs.items()}
    for i, (case, source) in enumerate(prepared):
        for name, (path, binary) in programs.items():
            for mode in ('vm', 'native'):
                command = [compiler, 'run', path] if mode == 'vm' else [binary]
                output = vm_outputs[name][i] if mode == 'vm' else recorder.run(
                    [*command, '--input', source, '--fuel', '50000000'], cwd=standalone,
                    env={**os.environ, 'PATH': ''})
                check(case, output)
        result['cases'].append(dict(id=case['id'], status='passed', source_sha256=digest(source)))
    for name, body, code in [('private-data', 'fn bad(p:&r::Paths){let _=p.data;}', 'E1012'),
                             ('private-body', 'fn bad(p:&r::Paths){let _=p.body;}', 'E1012'),
                             ('not-prepared', 'fn bad(p:r::Paths)->s::Prepared{return p;}', 'E2001')]:
        path = manifest(root / name, 'import compiler::reference_paths as r;import compiler::resource_storage as s;' + body + 'fn main(){}')
        target = path.parent / 'forbidden.exe'
        for command in ([compiler, 'check', path], [compiler, 'build', path, '-o', target, '--cc', cc, *QUERY_BUILD]):
            output = recorder.run(command, expected=1)
            require('error[' + code + ']' in output and not target.exists() and not target.with_suffix('.c').exists(), 'reference path owner upgraded or exposed private tables')
        result['owner_controls'].append(name)
    result.update(status='passed', reference_sources_verified=True)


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
        ctx.report.update(compiler_sha256=digest(compiler), reference_paths={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_paths'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-paths', run, tools=('cc',)),), complete_acceptance=False)
    print('reference-paths ' + report['status'] + ' (source metadata only)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

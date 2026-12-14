"""Observe signature-local runtime arenas; finite value proofs stay closed."""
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
from compiler import verify_resource_storage as storage
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/tagged-runtime.json'
TOKEN = dict(kind=0, start=0, end=0)
SPAN = dict(start=0, count=0)
NONE = {'None': True}
TABLES = (
    ('expressions', 'e', 'Expression', 'expression_count', 16,
     dict(syntax=0, node=dict(kind=0, token=NONE, left=0, right=0, arguments=SPAN, origin=TOKEN))),
    ('blocks', 'b', 'parser::Range', 'block_count', 8, SPAN),
    ('statements', 's', 'parser::Statement', 'statement_count', 16,
     dict(kind=0, item=NONE, byte_offset=0, name=NONE, type_name=NONE, then_block=NONE, else_block=NONE)),
    ('links', 'l', 'usize', 'link_count', 16, 0),
    ('initializers', 'i', 'parser::Initializer', 'initializer_count', 8, dict(name=TOKEN, value=0)),
    ('functions', 'f', 'Function', 'function_count', 4, dict(name=TOKEN, body=0)),
)


def require(test, message):
    if not test:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema'] == 1
            and data.get('component') == 'tagged-runtime-expressions'
            and data.get('range') == 'C2100-C2199', 'wrong runtime fixture scope')
    cases, probes = data['cases'], data['probes']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(2100, 2120)]
            and len({c['name'] for c in cases}) == 20, 'incomplete runtime matrix')
    require([c['id'] for c in probes] == ['seventy-predicate-calls'], 'missing wide ghost probe')
    for c in cases + probes:
        require(type(c['seed_exit']) is int and c['seed_exit'] in (0, 1, 2)
                and type(c['guard_at']) is int, 'invalid source boundary oracle')
        require(set(c['checked']) == {'phase', 'code', 'at'}
                and all(type(x) is int and x >= 0 for x in c['checked'].values()), 'missing final constructor/body boundary')
        if 'data' in c['expected']:
            d = c['expected']['data']
            require(type(d['syntax_expressions']) is int and d['syntax_expressions'] >= len(d['expressions']), 'invalid syntax count')
            require(all(len(d[name]) <= cap for name, _, _, _, cap, _ in TABLES), 'runtime observer capacity exceeded')
    return cases, probes


def driver():
    token = 'lex::Token{kind:0,start:0,end:0}'
    span = 'parser::Range{start:0,count:0}'
    zeros = dict(expressions='Expression{syntax:0,node:parser::Expression{kind:0,token:None,left:0,right:0,arguments:'+span+',origin:'+token+'}}',
                 blocks=span, statements='parser::Statement{kind:0,item:None,byte_offset:0,name:None,type_name:None,then_block:None,else_block:None}',
                 links='0', initializers='parser::Initializer{name:'+token+',value:0}', functions='Function{name:'+token+',body:0}')
    gets = dict(expressions='Expression{syntax:r::expression_source(p,i),node:r::expression_at(p,i)}',
                blocks='r::block(p,i)', statements='r::statement(p,i)', links='r::link(p,i)',
                initializers='r::initializer(p,i)', functions='Function{name:r::function(p,i).name,body:r::function(p,i).body}')
    fields, values, helpers, limits = ['syntax_expressions:usize'], ['syntax_expressions:r::syntax_expression_count(p)'], [], []
    for name, prefix, ty, count, cap, _ in TABLES:
        fields.append(name+':usize'); values.append(name+':r::'+count+'(p)')
        limits.append('r::'+count+'(&p)>'+str(cap))
        helpers.append('fn q_'+prefix+'(p:&r::Signatures,i:usize)->'+ty+'{if i<r::'+count+'(p){return '+gets[name]+';}return '+zeros[name]+';}')
        for i in range(cap):
            fields.append(f'{prefix}{i}:{ty}'); values.append(f'{prefix}{i}:q_{prefix}(p,{i})')
    return ('import compiler::resource_types as r;import compiler::parser as parser;import compiler::lexer as lex;import compiler::source as text;'
            'type Expression = {syntax:usize,node:parser::Expression};type Function = {name:lex::Token,body:usize};'
            'type Data = {'+','.join(fields)+'};type Output = {data:Option<Data>,error:Option<r::Diagnostic>};'
            + ''.join(helpers)+'fn collect(p:&r::Signatures)->Data{return Data{'+','.join(values)+'};}'
            'fn failure(code:u8)->Output{return Output{data:None,error:Some(r::Diagnostic{phase:255,code:code,position:text::Position{byte_offset:0,line:1,column:1}})};}'
            'fn main()->Output{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);if status!=0{return failure(status);}'
            'match text::from_bytes(bytes){Err(_)=>{return failure(254);},Ok(s)=>{match r::analyze(s){Err(e)=>{return Output{data:None,error:Some(e)};},'
            'Ok(p)=>{if '+ '||'.join(limits)+'{return failure(253);}return Output{data:Some(collect(&p)),error:None};},}},};}')


def guard_driver():
    return '''import compiler::source as text;import compiler::resource_flow as flow;
type Diagnostic = {phase:u8,code:u8,at:usize};
fn main()->Diagnostic{let mut bytes=vec_new::<u8>();let status=io_read_input(&mut bytes);
 if status!=0{return Diagnostic{phase:255,code:status,at:0};}
 match text::from_bytes(bytes){Err(_)=>{return Diagnostic{phase:255,code:254,at:0};},Ok(s)=>{
 let grants=vec_new::<flow::Grant>();match flow::analyze(s,64,&grants){
 Err(e)=>{return Diagnostic{phase:e.phase,code:e.code,at:e.position.byte_offset};},
 Ok(_)=>{return Diagnostic{phase:0,code:0,at:0};},};},};}
'''


def expected(case):
    e = case['expected']
    if 'error' in e:
        x = e['error']
        return dict(data=NONE, error={'Some': dict(phase=x['phase'], code=x['code'], position=position(case['source'].encode(), x['byte_offset']))})
    d = e['data']; out = dict(syntax_expressions=d['syntax_expressions'])
    for name, prefix, _, _, cap, zero in TABLES:
        out[name] = len(d[name])
        for i in range(cap):
            out[f'{prefix}{i}'] = copy.deepcopy(d[name][i] if i < len(d[name]) else zero)
    return dict(data={'Some': out}, error=NONE)


def guard_expected(case):
    return copy.deepcopy(case['checked'])


def check(case, raw):
    value = protocol.decode(raw)
    protocol.require_equal(case, value, protocol.returned(expected(case)), 'runtime_arena_mismatch')
    return value['value']


def negative_controls(case, value):
    selected = copy.deepcopy(value)
    if 'Some' in selected['data']:
        d = selected['data']['Some']; keys = {'syntax_expressions'}
        for name, prefix, _, _, cap, _ in TABLES:
            keys.add(name); keys.update(f'{prefix}{i}' for i in range(min(cap, d[name]+1)))
        selected['data']['Some'] = {k: v for k, v in d.items() if k in keys}
    count = 0
    for path, old in storage.scalar_paths(selected):
        bad = copy.deepcopy(value); cursor = bad
        for k in path[:-1]: cursor = cursor[k]
        cursor[path[-1]] = not old if type(old) is bool else old+1
        try: check(case, json.dumps(protocol.returned(bad)))
        except ValueError: count += 1
        else: raise ValueError('runtime observation mutation accepted: '+repr(path))
    return count


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', runtime_partition_verified=False, constructors_verified=False,
                  member_refinements_verified=False, public_match_semantics_verified=False,
                  cleanup_verified=False, user_codegen_verified=False, cases=[], probes=[], semantic_guards=[], mutations=0, protocol_controls=[], reference_decisions=[])
    result['manifest_sha256'] = digest(FIXTURES)
    root = recorder.directory / 'tagged-runtime'; root.mkdir(); isolated = root / 'standalone'; isolated.mkdir()
    def project(name, source):
        folder = root / (name + "-source"); folder.mkdir(); (folder/'main.cappu').write_text(source, encoding='utf8', newline='\n')
        manifest = folder/'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='+json.dumps(COMPILER_MANIFEST.as_posix())+'\n', encoding='utf8')
        return manifest
    def build(name, source):
        manifest = project(name, source); target = root/(name+('.exe' if os.name == 'nt' else ''))
        recorder.run([compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD]); copied = isolated/target.name; shutil.copy2(target, copied)
        result.setdefault('emitters', []).append(dict(name=name, c_sha256=digest(target.with_suffix('.c')), binary_sha256=digest(copied)))
        return manifest, copied
    manifest, native = build('consumer', driver()); guard_manifest, guard = build('guard', guard_driver())
    cases, probes = fixtures()
    for case in cases+probes:
        folder = root/case['id']; folder.mkdir(); source = folder/'source.cappu'; source.write_bytes(case['source'].encode())
        outputs = []
        for mode in ('vm', 'native'):
            command = [compiler, 'run', manifest] if mode == 'vm' else [native]
            out = recorder.run([*command, '--input', source, '--fuel', '100000000'], cwd=isolated,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            value = check(case, out); outputs.append(protocol.decode(out)); (folder/(mode+'.json')).write_text(out, encoding='utf8')
            if mode == 'native':
                result['mutations'] += negative_controls(case, value)
                for replacement in (False, 0.0):
                    bad = protocol.decode(out); bad['choices_used'] = replacement
                    try: check(case, json.dumps(bad))
                    except ValueError: result['protocol_controls'].append(case['id']+'-'+repr(replacement))
                    else: raise ValueError('invalid runtime result protocol accepted')
        require(protocol.exact(outputs[0], outputs[1]), 'VM/native runtime arenas differ')
        for mode in ('vm', 'native'):
            command = [compiler, 'run', guard_manifest] if mode == 'vm' else [guard]
            out = recorder.run([*command, '--input', source, '--fuel', '100000000'], cwd=isolated,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            require(protocol.exact(protocol.decode(out), protocol.returned(guard_expected(case))), 'runtime partition opened an unchecked body owner')
        recorder.run([compiler, 'check', source], expected=case['seed_exit'], kind='reference_decision_mismatch')
        result['probes' if case in probes else 'cases'].append(dict(id=case['id'], status='passed', source_sha256=digest(source), output_sha256=digest(folder/'native.json')))
        result['semantic_guards'].append(dict(id=case['id'], status='passed'))
        result['reference_decisions'].append(dict(id=case['id'], exit=case['seed_exit']))
    result.update(status='passed', runtime_partition_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True); parser.add_argument('--cc')
    parser.add_argument('--output', type=Path); parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0: parser.error('--timeout must be positive')
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file(): raise verify.Failure('tool_missing', 'Stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), tagged_runtime={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['tagged_runtime'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None: os.environ['CC'] = args.cc
        folder = (args.output or ROOT/'build/tagged-runtime'/uuid.uuid4().hex).resolve()
        report = verify.run_gates(folder, args.timeout, gates=(verify.Gate('tagged-runtime', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None: os.environ.pop('CC', None)
        else: os.environ['CC'] = previous
    print('Runtime partition', report['status'], '(not constructor or matching semantics)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

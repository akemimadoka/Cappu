"""Verify public ownership summary syntax and the still-closed semantic entries."""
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
from compiler import verify_aggregate_parser as aggregate
from compiler import verify_resource_parser as resource
from compiler import verify_scalar_reference as protocol
from compiler import verify_c11, verify_aggregate_c11
from compiler.verify_lexer import COMPILER_MANIFEST, digest, position, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/resource-cleanup/ownership-parser.json'


def require(test, message):
    if not test:
        raise ValueError(message)


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf8'))
    require(type(data.get('schema')) is int and data['schema'] == 1 and data.get('component') == 'ownership-parser'
            and data.get('scope') == 'syntax-only', 'invalid ownership syntax manifest')
    cases = data['cases']
    require([c['id'] for c in cases] == [f'C{i}' for i in range(785, 809)]
            and len({c['name'] for c in cases}) == 24
            and sum('ownership' in c['expected'] for c in cases) == 10, 'missing ownership syntax cases')
    return cases


def check_tree(raw, source, expected):
    aggregate.row(raw, 14)
    require(type(raw[0]) is int and raw[0] == 4, 'wrong ownership AST version')
    if any(raw[i] for i in (5, 6, 7)):
        old = resource.read_tree([3, *raw[1:9]], source)
        base = old.pop('base')
    else:
        require(raw[8] == [], 'orphan type modifier capabilities')
        base = aggregate.read_tree([2, *raw[1:5]], source)
        old = dict(concepts=[], externals=[], type_uses=[])
    # The five new arenas are frozen raw tables. Do not normalize away tokens,
    # source occurrences, optional tags, empty ranges, or the function owner.
    actual = dict(base=base, resources=old, ownership=raw[9:])
    require(protocol.exact(actual, expected), 'ownership AST differs from frozen tables')


def negative_controls(raw, source, expected):
    changes = []
    def add(name, mutate):
        bad = copy.deepcopy(raw); mutate(bad); changes.append((name, bad))
    add('wrong-function-owner', lambda r: r[9][0].__setitem__(0, 999))
    add('wrong-ensures-source-token', lambda r: r[9][0].__setitem__(1, copy.deepcopy(r[9][0][2])))
    add('missing-clause', lambda r: r[10].pop())
    add('wrong-input-occurrence', lambda r: r[10][-1].__setitem__(3, 0))
    add('boolean-clause-kind', lambda r: r[10][0].__setitem__(0, True))
    add('wrong-path-root', lambda r: r[11][0].__setitem__(0, copy.deepcopy(r[11][1][0])))
    add('wrong-segment-range', lambda r: r[11][0][1].__setitem__(0, 1))
    add('wrong-segment-token-kind', lambda r: r[12][0].__setitem__(0, 3))
    add('missing-consume-capability', lambda r: r[13].pop())
    add('wrong-consume-operator', lambda r: r[13][0].__setitem__(0, copy.deepcopy(r[13][0][1])))
    add('wrong-capability-occurrence', lambda r: r[13][0].__setitem__(1, copy.deepcopy(r[13][1][1])))
    add('erased-summary-as-old-tree', lambda r: r.__setitem__(slice(None), [3, *r[1:9]]))
    for name, bad in changes:
        try:
            check_tree(bad, source, expected)
        except (ValueError, KeyError, IndexError):
            continue
        raise ValueError('corrupt ownership AST passed: ' + name)
    return [name for name, _ in changes]


GUARD = '''import compiler::resource_typed as r;import compiler::source as text;
type Output = {accepted:bool,error:Option<r::Diagnostic>};
fn main()->Output{let mut b=vec_new::<u8>();let status=io_read_input(&mut b);
if status!=0{return Output{accepted:false,error:None};}
match text::from_bytes(b){Err(_)=>{return Output{accepted:false,error:None};},Ok(s)=>{
match r::analyze(s,64){Err(e)=>{return Output{accepted:false,error:Some(e)};},Ok(_)=>{return Output{accepted:true,error:None};},};},};}
'''


def check_guard(case, out):
    at = case['expected']['ownership'][0][0][1][1]
    want = protocol.returned(dict(accepted=False, error={'Some': dict(phase=2, code=10,
                              position=position(case['source'].encode(), at))}))
    protocol.require_equal(case, protocol.decode(out), want, 'unchecked_ownership_summary_was_accepted')


def accept(recorder, compiler, cc, result):
    result.update(status='incomplete', syntax_verified=False, ownership_contracts_verified=False,
                  capability_flow_verified=False, cases=[], semantic_guards=[], emitters=[])
    root = recorder.directory / 'ownership-parser'; root.mkdir()
    standalone = root / 'standalone'; standalone.mkdir(); suffix = '.exe' if os.name == 'nt' else ''
    cases = fixtures()
    def build(name, manifest):
        target = root / (name + suffix)
        recorder.run([compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD])
        copied = standalone / target.name; shutil.copy2(target, copied)
        result['emitters'].append(dict(name=name, binary=copied.relative_to(recorder.directory).as_posix(),
                                       binary_sha256=digest(copied), c=target.with_suffix('.c').relative_to(recorder.directory).as_posix(),
                                       c_sha256=digest(target.with_suffix('.c'))))
        return copied
    parser = build('parser', COMPILER_MANIFEST)
    for case in cases:
        folder = root / case['id']; folder.mkdir()
        source = folder / 'input.cappu'; source.write_bytes(case['source'].encode())
        error = case['expected'].get('diagnostic'); outputs = []
        for mode in ('vm', 'native'):
            target = folder / (mode + '.json')
            cmd = [compiler, 'run', COMPILER_MANIFEST] if mode == 'vm' else [parser]
            out = recorder.run([*cmd, '--input', source, '--output', target, '--fuel', '50000000'],
                               expected=13 if error else 0, cwd=standalone,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            verify_c11.check_driver(case['id'], out, 3 if error else 0, error['code'] if error else 0,
                                    position(source.read_bytes(), error['byte_offset']) if error else None)
            require(target.exists() is (error is None), 'wrong ownership AST output presence')
            if not error:
                raw = protocol.decode(target.read_text(encoding='utf8'))
                check_tree(raw, source.read_bytes(), case['expected']); outputs.append(target.read_bytes())
                if case['id'] == 'C787' and mode == 'native':
                    result['negative_controls'] = negative_controls(raw, source.read_bytes(), case['expected'])
        row = dict(id=case['id'], status='passed', directory=folder.relative_to(recorder.directory).as_posix(),
                   source_sha256=digest(source))
        if not error:
            require(outputs[0] == outputs[1], 'VM/native ownership AST differs')
            row['output_sha256'] = digest(folder / 'native.json')
        result['cases'].append(row)
    for name, driver in [('scalar', verify_c11.DRIVER), ('aggregate', verify_aggregate_c11.DRIVER)]:
        emitter = build(name, driver)
        for case in cases[:10]:
            expected = case['expected']; offsets = [expected['ownership'][0][0][1][1]]
            offsets += [e['byte_offset'] for e in expected['resources']['externals']]
            offsets += [c['byte_offset'] for t in expected['resources']['type_uses'] for c in t['capabilities']]
            source = root / case['id'] / 'input.cappu'
            for mode in ('vm', 'native'):
                target = root / (case['id'] + '-' + name + '-' + mode + '.c')
                cmd = [compiler, 'run', driver] if mode == 'vm' else [emitter]
                out = recorder.run([*cmd, '--input', source, '--output', target, '--fuel', '50000000'],
                                   expected=13, cwd=standalone, env={**os.environ, 'PATH': ''} if mode == 'native' else None)
                verify_c11.check_driver(case['id'], out, 3, 74, position(source.read_bytes(), min(offsets)))
                require(not target.exists(), 'unchecked summary emitted user C')
            result['semantic_guards'].append(name + '-' + case['id'])
    folder = root / 'guard-source'; folder.mkdir()
    (folder / 'main.cappu').write_text(GUARD, encoding='utf8'); manifest = folder / 'cappu.toml'
    manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler=' + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n', encoding='utf8')
    guard = build('guard', manifest)
    for case in cases[:10]:
        source = root / case['id'] / 'input.cappu'
        for mode in ('vm', 'native'):
            cmd = [compiler, 'run', manifest] if mode == 'vm' else [guard]
            out = recorder.run([*cmd, '--input', source, '--fuel', '50000000'], cwd=standalone,
                               env={**os.environ, 'PATH': ''} if mode == 'native' else None)
            check_guard(case, out)
        result['semantic_guards'].append('resource-types-' + case['id'])
    result.update(status='passed', syntax_verified=True)


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', required=True, type=Path); parser.add_argument('--cc')
    parser.add_argument('--output', type=Path); parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), ownership_parser_manifest_sha256=digest(FIXTURES), ownership_parser={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['ownership_parser'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/ownership-parser' / uuid.uuid4().hex).resolve()
        r = verify.run_gates(directory, args.timeout, gates=(verify.Gate('ownership-parser', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print(f"Ownership parser {r['status']} (scoped): {directory / 'report.json'}")
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[r['status']]


if __name__ == '__main__':
    raise SystemExit(main())

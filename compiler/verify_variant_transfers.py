"""Verify original identities across two finite tagged ownership endpoints."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from compiler import verify_resource_flow as flow
from compiler import verify_scalar_reference as protocol
from compiler import verify_variant_flow as union
from compiler import verify_variant_inputs as inputs
from compiler.verify_lexer import COMPILER_MANIFEST, digest, QUERY_BUILD

FIXTURES = ROOT / 'compiler/fixtures/variants/two-tagged-routes.json'


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    flow.require(type(data.get('schema')) is int and data['schema'] == 1
                 and data.get('component') == 'variant-two-tagged-routes'
                 and data.get('range') == 'C3400-C3499', 'wrong two-tagged route scope')
    cases = data['cases']
    flow.require([c['id'] for c in cases] == [f'C{i}' for i in range(3400, 3437)],
                 'missing two-tagged route case')
    flow.require(len({c['name'] for c in cases}) == len(cases), 'duplicate route case name')
    for case in cases:
        flow.require(hashlib.sha256(case['source'].encode()).hexdigest() == case['source_sha256'],
                     'frozen two-tagged Source changed')
        flow.require(type(case['bits']) is int and case['bits'] == 64
                     and type(case['seed_exit']) is int and case['seed_exit'] in (0, 1, 2)
                     and type(case['fuel']) is int and 50000000 <= case['fuel'] <= 100000000
                     and len(case['queries']) <= 8, 'wrong route target/reference/budget')
        for query in case['queries']:
            flow.require(set(query) == {'kind', 'index', 'aux'}
                         and query['kind'] in (13, 14, 15, 16, 17)
                         and all(type(v) is int and v >= 0 for v in query.values()),
                         'wrong route observation query')
    return cases


def accept(recorder, compiler, cc, result):
    result.update(two_tagged_endpoints_verified=False, user_variant_execution_verified=False,
                  manifest_sha256=digest(FIXTURES))
    union.accept(recorder, compiler, cc, result, cases=fixtures(),
                 directory='variant-two-tagged-routes', observer=inputs.driver())
    result['owner_controls'] = []
    root = recorder.directory / 'variant-two-tagged-routes'
    for name, body, code in (
        ('private-fresh-output-table', 'import compiler::resource_contracts as c;fn bad(p:&c::Contracts){let _=p.data.fresh_outputs;}fn main(){}', 'E1012'),
        ('tag-predicate-not-checked', 'import compiler::resource_path_state as s;import compiler::resource_flow as f;fn bad(p:s::TagPredicate)->f::Checked{return p;}fn main(){}', 'E2001'),
    ):
        folder = root / name
        folder.mkdir()
        (folder / 'main.cappu').write_text(body, encoding='utf-8', newline='\n')
        manifest = folder / 'cappu.toml'
        manifest.write_text('[modules]\nmain="main.cappu"\n[dependencies]\ncompiler='
                            + json.dumps(COMPILER_MANIFEST.as_posix()) + '\n',
                            encoding='utf-8', newline='\n')
        target = folder / 'forbidden.exe'
        for command in ([compiler, 'check', manifest],
                        [compiler, 'build', manifest, '-o', target, '--cc', cc, *QUERY_BUILD]):
            raw = recorder.run(command, expected=1)
            flow.require('error[' + code + ']' in raw and not target.exists()
                         and not target.with_suffix('.c').exists(), 'forged Checked route owner')
        result['owner_controls'].append(name)
    result['two_tagged_endpoints_verified'] = True


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--cc')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--timeout', type=float, default=900)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')

    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), variant_transfers={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['variant_transfers'])

    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        report = verify.run_gates(
            (args.output or ROOT / 'build/variant-transfers' / uuid.uuid4().hex).resolve(),
            args.timeout, gates=(verify.Gate('variant-transfers', run, tools=('cc',)),),
            complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Two tagged ownership endpoints', report['status'], '(user execution pending)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

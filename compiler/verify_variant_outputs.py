"""Check fresh linear union outputs; input member routes and cleanup remain separate."""
import argparse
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
from compiler.verify_lexer import digest

FIXTURES = ROOT / 'compiler/fixtures/variants/outputs.json'


def fixtures():
    data = protocol.decode(FIXTURES.read_text(encoding='utf-8'))
    flow.require(type(data.get('schema')) is int and data['schema'] == 1
                 and data.get('component') == 'variant-conditional-outputs'
                 and data.get('range') == 'C1900-C1949', 'invalid conditional output scope')
    rows = data['cases']
    flow.require([c['id'] for c in rows] == [f'C{i}' for i in range(1900, 1932)]
                 and len({c['name'] for c in rows}) == 32, 'incomplete conditional output matrix')
    for c in rows:
        flow.require(type(c['bits']) is int and c['bits'] == 64 and len(c['queries']) <= 8
                     and len(c['grants']) <= 64, 'conditional output capacity exceeded')
        for q in c['queries']:
            flow.require(set(q) == {'kind', 'index', 'aux'} and q['kind'] == 11
                         and all(type(v) is int and v >= 0 for v in q.values()), 'invalid output query')
        if 'queries' in c['expected']:
            flow.require(len(c['queries']) == len(c['expected']['queries']), 'missing output observations')
    return rows


def accept(recorder, compiler, cc, result):
    result['conditional_union_outputs_verified'] = False
    union.accept(recorder, compiler, cc, result, cases=fixtures(), directory='variant-outputs')
    result['conditional_union_outputs_verified'] = True


def main(argv=None):
    import verify
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cappu', type=Path, required=True)
    parser.add_argument('--cc')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--timeout', type=float, default=600)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    def run(ctx):
        compiler = args.cappu.resolve()
        if not compiler.is_file():
            raise verify.Failure('tool_missing', 'Stage 0 executable missing', incomplete=True)
        ctx.report.update(compiler_sha256=digest(compiler), variant_outputs_manifest_sha256=digest(FIXTURES), variant_outputs={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['variant_outputs'])
    previous = os.environ.get('CC')
    try:
        if args.cc is not None:
            os.environ['CC'] = args.cc
        directory = (args.output or ROOT / 'build/variant-outputs' / uuid.uuid4().hex).resolve()
        report = verify.run_gates(directory, args.timeout, gates=(verify.Gate('variant-outputs', run, tools=('cc',)),), complete_acceptance=False)
    finally:
        if previous is None:
            os.environ.pop('CC', None)
        else:
            os.environ['CC'] = previous
    print('Conditional union outputs', report['status'], '(not cleanup or user code generation)')
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

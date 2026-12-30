"""Execute F0-generated C for by-value data instances (G5) against frozen Stage 0 results."""
import argparse
import json
from pathlib import Path

from compiler import verify_generic_native as native
from compiler.verify_lexer import digest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/generics/instance-native.json'
VM = ('IN-02', 'IN-10', 'IN-17', 'IN-28', 'IN-35', 'IN-38')


def validate(doc):
    return native.validate(doc, scope='f0-instance-native', prefix='IN')


def fixtures():
    return validate(json.loads(FIXTURES.read_text(encoding='utf-8')))


def accept(recorder, compiler, cc, result):
    native.run_cases(recorder, compiler, cc, result, fixtures(), 'instance-native', VM, 'instance_native_verified')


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
        ctx.report.update(compiler_sha256=digest(compiler), instance_native={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['instance_native'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('instance-native', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('instance-native ' + report['status'])
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

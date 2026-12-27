"""Execute F0-generated C for direct reference returns (A4c-R4b) against frozen Stage 0 run output and diagnostics."""
import argparse
import json
from pathlib import Path

from compiler import verify_generic_native as native
from compiler import verify_local_references as local
from compiler.verify_lexer import digest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/returns.json'
VM = ('RR-01', 'RR-30', 'RR-45', 'RR-49', 'RR-51', 'RR-54',
      'RR-57', 'RR-63', 'RR-69', 'RR-73', 'RR-75', 'RR-98', 'RR-100')
# Checker diagnostics F0 reproduces at Stage 0's exact position. Signature
# summary errors (E2010) match by code: Stage 0 reports them at the function.
EXACT = {'E2007': 12, 'E3006': 11, 'E3001': 13, 'E3005': 14, 'E3010': 15}
CODED = {'E2010': (11,)}


def validate(doc):
    cases = native.validate(doc, scope='f0-reference-returns', prefix='RR')
    return local.parity(cases, EXACT, CODED, VM, 'reference_returns_mismatch')


def fixtures():
    return validate(json.loads(FIXTURES.read_text(encoding='utf-8')))


def accept(recorder, compiler, cc, result):
    native.run_cases(recorder, compiler, cc, result, fixtures(), 'reference-returns', VM, 'reference_returns_verified')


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
        ctx.report.update(compiler_sha256=digest(compiler), reference_returns={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_returns'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-returns', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('reference-returns ' + report['status'])
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

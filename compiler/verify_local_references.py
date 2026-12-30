"""Execute F0-generated C for local reference borrows (A4c-R4a) against frozen Stage 0 run output and diagnostics."""
import argparse
import json
from pathlib import Path

from compiler import verify_generic_native as native
from compiler.verify_lexer import digest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/locals.json'
TAILS = FIXTURES.with_name('match-tails.json')
CONTEXTS = FIXTURES.parents[1] / 'variants/match-operand-context.json'
NESTED = CONTEXTS.with_name('nested-match-tails.json')
NESTED_VM = ('NC-01', 'NC-05', 'NC-11', 'NC-13', 'NC-18', 'NC-21', 'NC-25', 'NC-27', 'NC-36')
CONTEXT_VM = ('MC-01', 'MC-03', 'MC-12', 'MC-13', 'MC-25', 'MC-31', 'MC-32', 'MC-38', 'MC-42', 'MC-44')
TAIL_VM = ('MT-01', 'MT-04', 'MT-09', 'MT-12', 'MT-14', 'MT-19',
           'MT-21', 'MT-25', 'MT-40', 'MT-44', 'MT-50', 'MT-51',
           'MT-56', 'MT-62', 'MT-63', 'MT-67')
OUTER = FIXTURES.with_name('outer-references.json')
OUTER_VM = ('OR-01', 'OR-07', 'OR-09', 'OR-11', 'OR-16', 'OR-26')
VM = ('LR-01', 'LR-23', 'LR-85', 'LR-86', 'LR-99', 'LR-102', 'LR-104', 'LR-107', 'LR-113', 'LR-122')
# Borrow-check diagnostics F0 must reproduce at Stage 0's exact position.
EXACT = {'E3006': 11, 'E3001': 13}
# Writes through a shared local are unsupported in F0 (10); exclusive borrows through one are 12.
CODED = {'E2007': (10, 12)}


def parity(cases, exact, coded, vm, kind):
    """Stage 0 diagnostics in `exact` must match F0's checker code and position; `coded` ones one of the listed codes only."""
    for c in cases:
        e = c['expected']
        if e['status'] != 'rejected':
            continue
        s0, f0 = e['stage0'], e['f0']
        if s0['code'] in exact:
            native.require((f0['stage'], f0['code'], f0['line'], f0['column'])
                           == (4, exact[s0['code']], s0['line'], s0['column']),
                           f"{c['id']}: diagnostic differs from Stage 0", kind)
        elif s0['code'] in coded:
            native.require(f0['stage'] == 4 and f0['code'] in coded[s0['code']], f"{c['id']}: diagnostic code differs", kind)
    native.require(all(c in {x['id'] for x in cases} for c in vm), 'VM cases missing', kind)
    return cases


def validate(doc):
    cases = native.validate(doc, scope='f0-local-references', prefix='LR')
    return parity(cases, EXACT, CODED, VM, 'local_references_mismatch')


def fixtures():
    return validate(json.loads(FIXTURES.read_text(encoding='utf-8')))


def match_tails():
    cases = native.validate(json.loads(TAILS.read_text(encoding='utf-8')),
                            scope='f0-match-tail-references', prefix='MT')
    return parity(cases, EXACT, CODED, TAIL_VM, 'match_tail_references_mismatch')


def outer_references():
    cases = native.validate(json.loads(OUTER.read_text(encoding='utf-8')),
                            scope='f0-outer-arm-references', prefix='OR')
    return parity(cases, EXACT, CODED, OUTER_VM, 'outer_references_mismatch')


def operand_contexts():
    cases = native.validate(json.loads(CONTEXTS.read_text(encoding='utf-8')),
                            scope='f0-match-operand-context', prefix='MC')
    return parity(cases, {'E2003': 9}, {}, CONTEXT_VM, 'match_operand_context_mismatch')


def nested_tails():
    cases = native.validate(json.loads(NESTED.read_text(encoding='utf-8')),
                            scope='f0-nested-match-tails', prefix='NC')
    # E2003 points at the match. An incompatible result is diagnosed at
    # the pattern whose tail conflicts with the existing constraint.
    return parity(cases, {'E2003': 9}, {'E2001': (19,), 'E2005': (19,)}, NESTED_VM, 'nested_match_tails_mismatch')


def accept(recorder, compiler, cc, result):
    cases = fixtures() + match_tails() + outer_references() + operand_contexts() + nested_tails()
    vm = VM + TAIL_VM + OUTER_VM + CONTEXT_VM + NESTED_VM
    native.run_cases(recorder, compiler, cc, result, cases, 'local-references', vm, 'local_references_verified')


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
        ctx.report.update(compiler_sha256=digest(compiler), local_references={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['local_references'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('local-references', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('local-references ' + report['status'])
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

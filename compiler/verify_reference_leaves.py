"""Execute F0-generated C for per-leaf record reference results (A4c-R4c, D077) against frozen Stage 0 run output and diagnostics."""
import argparse
import json
import os
from pathlib import Path
import sys

from compiler import allocation_faults as faults
from compiler import verify_generic_native as native
from compiler import verify_local_references as local
from compiler.verify_lexer import digest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'compiler/fixtures/references/leaves.json'
VM = ('RL-01', 'RL-40', 'RL-57', 'RL-68', 'RL-72', 'RL-82', 'RL-93')
# Checker diagnostics F0 reproduces at Stage 0's exact position. Signature
# summary errors, unsupported nested borrows, argument (8) and constructor field (14)
# types match by code: the two
# frontends locate those errors on different tokens.
EXACT = {'E2007': 12, 'E2008': 13, 'E3006': 11, 'E3001': 13, 'E3010': 15}
CODED = {'E2010': (11,), 'E0002': (10,), 'E2001': (8, 14)}
# Every vector growth fails in turn: nested and shallow conflicts, a double
# move, a wrong summary, and one accepted program.
FAULTS = ('RL-53', 'RL-93', 'RL-97', 'RL-100', 'RL-114', 'RL-115')


def validate(doc):
    cases = native.validate(doc, scope='f0-reference-leaves', prefix='RL')
    return local.parity(cases, EXACT, CODED, VM, 'reference_leaves_mismatch')


def fixtures():
    return validate(json.loads(FIXTURES.read_text(encoding='utf-8')))


def accept(recorder, compiler, cc, result):
    native.run_cases(recorder, compiler, cc, result, fixtures(), 'reference-leaves', VM, 'reference_leaves_verified')
    allocation_faults(recorder, cc, result)


def allocation_faults(recorder, cc, result):
    """Rebuild the emitter with one selectable failing growth and sweep all of them."""
    result['allocation_faults_verified'] = False
    root = recorder.directory / 'reference-leaves'
    source = root / 'faults.c'
    source.write_text(faults.instrument((root / 'emitter.c').read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
    emitter = root / ('faults' + ('.exe' if os.name == 'nt' else ''))
    recorder.run([cc, '-std=c11', '-O1', source, '-o', emitter], kind='native_build_failure')

    def sweep(case):
        return lambda child: json.loads(child.run(
            [sys.executable, '-m', 'compiler.allocation_faults', emitter, root / case / 'input.bin'],
            kind='allocation_fault_accepted'))
    rows = recorder.parallel([(f'faults-{case}', sweep(case)) for case in FAULTS])
    native.require(all(row['growths'] and not row['bad'] for row in rows), 'allocation sweep incomplete')
    result['allocation_faults'] = [dict(id=case, growths=row['growths']) for case, row in zip(FAULTS, rows)]
    result['allocation_faults_verified'] = True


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
        ctx.report.update(compiler_sha256=digest(compiler), reference_leaves={})
        accept(ctx.recorder, compiler, ctx.cc, ctx.report['reference_leaves'])
    report = verify.run_gates(args.output.resolve(), gates=(verify.Gate('reference-leaves', run, tools=('cc',)),),
                              complete_acceptance=False)
    print('reference-leaves ' + report['status'])
    return {'passed': 0, 'failed': 1, 'incomplete': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())

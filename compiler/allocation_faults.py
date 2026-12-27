"""Fail every vector growth of the F0 emitter in turn: a refused program must never be accepted."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

VARIABLE = 'CAPPU_FAIL_GROWTH'
COUNT = re.compile(rb'^growths (\d+)\r?$', re.M)
# Only real growth is a failure point; a push within capacity cannot fail.
GROWTH = re.compile(r'\nint cp_vec_grow\([^;{]*\{.*?\n    if \(vector->len < vector->cap\) return 1;\n', re.S)
# Growth 0 fails nothing and reports how many there are.
FAULT = f'''    {{
        static long growths = 0, target = -1;
        if (target < 0) {{ const char *text = getenv("{VARIABLE}"); target = text ? atol(text) : 0; }}
        ++growths;
        if (target == 0) fprintf(stderr, "growths %ld\\n", growths);
        if (growths == target) return 0;
    }}
'''


def instrument(source):
    """The emitter's generated C with one selectable failing growth."""
    found = GROWTH.findall(source)
    if len(found) != 1:
        raise ValueError(f'expected one vector growth function, found {len(found)}')
    return GROWTH.sub(lambda m: m.group(0) + FAULT, source)


def wrong(baseline, observed):
    """Why an injected run is unacceptable, or None. Each run is (stage, code, generated C or None).

    A trap has stage None. An accepted program may still be refused, and a push
    that is retried may still succeed, but only with the same C.
    """
    stage, code, output = observed
    if stage == 0 and code == 0:
        if baseline[:2] != (0, 0):
            return 'accepted a refused program'
        return None if output == baseline[2] else 'generated different C'
    return None if output is None else 'failed but wrote C'


def execute(emitter, payload, target, growth, timeout):
    result = subprocess.run([str(emitter), '--input', str(payload), '--output', str(target), '--fuel', '500000000'],
                            env={**os.environ, VARIABLE: str(growth)}, capture_output=True, timeout=timeout)
    output = target.read_bytes() if target.exists() else None
    try:
        document = json.loads(result.stdout)
    except ValueError as error:
        raise RuntimeError(f'growth {growth}: no outcome, exit {result.returncode}') from error
    if document.get('status') != 'returned':
        return (None, None, output), result.stderr
    return (document['value']['stage'], document['value']['code'], output), result.stderr


def sweep(emitter, payload, directory, workers, timeout):
    baseline, log = execute(emitter, payload, directory / 'baseline.c', 0, timeout)
    counts = COUNT.findall(log)
    if baseline[0] is None or not counts:
        raise RuntimeError(f'baseline did not return with growths: {baseline[:2]}')

    def attempt(growth):
        target = directory / f'{growth}.c'
        observed, _ = execute(emitter, payload, target, growth, timeout)
        target.unlink(missing_ok=True)
        return dict(growth=growth, reason=wrong(baseline, observed))
    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(attempt, range(1, int(counts[-1]) + 1)))
    return dict(stage=baseline[0], code=baseline[1], growths=len(rows), bad=[r for r in rows if r['reason']])


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('emitter', type=Path)
    p.add_argument('payload', type=Path)
    p.add_argument('--workers', type=int, default=1)
    p.add_argument('--timeout', type=float, default=60)
    args = p.parse_args(argv)
    with tempfile.TemporaryDirectory(dir=args.payload.parent) as directory:
        result = sweep(args.emitter, args.payload, Path(directory), args.workers, args.timeout)
    print(json.dumps(result))
    return 1 if result['bad'] else 0


if __name__ == '__main__':
    sys.exit(main())

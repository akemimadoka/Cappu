"""Run fast per-lane or per-gate checks using the verify.py gate registry.

This script is for local iteration only and NEVER counts as full acceptance.
Use `python verify.py` for core checks and `python verify.py --full` before merging.
"""
import argparse
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import verify


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lane", action="append", default=[],
        help=f"select all gates for a lane ({', '.join(verify.VALID_LANES)}; repeatable)",
    )
    parser.add_argument(
        "--gate", action="append", default=[],
        help="select a specific registered gate by name (repeatable; pulls dependencies)",
    )
    parser.add_argument("--list", action="store_true", help="list registered gates and exit")
    parser.add_argument("--output", type=Path, help="new, nonexistent evidence directory")
    parser.add_argument("--timeout", type=float, default=600, help="per-command timeout in seconds")
    args = parser.parse_args(argv)

    if args.list:
        print(verify.format_gates())
        return 0
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if not args.lane and not args.gate:
        parser.error("specify at least one --lane or --gate (for full acceptance, run `python verify.py --full`)")

    try:
        selected = verify.resolve_gates(names=args.gate, lanes=args.lane)
    except (ValueError, verify.Failure) as error:
        print(f"quick-check[invalid_selection]: {error}", file=sys.stderr)
        return 2

    directory = args.output or ROOT / "build/quick-check" / uuid.uuid4().hex
    selection = {
        "lanes": [lane.lower() for lane in args.lane],
        "gates": list(args.gate),
        "resolved": [gate.name for gate in selected],
    }
    try:
        report = verify.run_gates(
            directory.resolve(),
            args.timeout,
            gates=selected,
            complete_acceptance=False,
            selection=selection,
        )
    except (OSError, ValueError) as error:
        print(f"quick-check[incomplete]: {error}", file=sys.stderr)
        return 2
    print(
        f"Quick check {report['status']} (partial check, NOT full acceptance; "
        f"run `python verify.py --full` before merging): {directory.resolve() / 'report.json'}",
        flush=True,
    )
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())

"""Validate a CI report's exact profile and revision, and write its job summary."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import verify


def validate(report, profile, revision):
    expected = [gate.name for gate in verify.profile_gates(profile)]
    stages = report.get("stages", [])
    return (
        report.get("schema") == 1
        and report.get("status") == "passed"
        and report.get("profile") == profile
        and report.get("revision") == revision
        and report.get("worktree") == []
        and report.get("complete_acceptance") is (profile == "full")
        and isinstance(stages, list)
        and [stage.get("name") for stage in stages] == expected
        and all(stage.get("status") == "passed" for stage in stages)
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--profile", choices=("core", "full"), required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args(argv)
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        valid = validate(report, args.profile, args.revision)
        stages = report.get("stages", [])
        lines = [f"{args.profile} verification: **{report.get('status')}**", "",
                 "| Gate | Result |", "| --- | --- |"]
        lines += [f"| {stage.get('name')} | {stage.get('status')} |" for stage in stages]
        lines += ["", f"Exact profile and revision check: **{'passed' if valid else 'failed'}**.",
                  "Core checks are partial; only full verification can satisfy merge acceptance."]
    except (OSError, ValueError, TypeError, AttributeError) as error:
        valid = False
        lines = [f"{args.profile} verification has no valid complete report: {error}"]
    args.summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())

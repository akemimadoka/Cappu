"""Validate a CI report's exact profile and revision, and write its job summary."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import verify


def validate(report, profile, revision, base=None):
    """Accept only a passed report for exactly this profile and revision.

    A full report may skip path-scoped gates only when CI scoped it against
    `base`; each skip is re-derived here from the recorded changed files, so a
    report cannot skip a gate that its own change set affects.
    """
    gates = verify.profile_gates(profile)
    stages = report.get("stages", [])
    if not (
        report.get("schema") == 1
        and report.get("status") == "passed"
        and report.get("profile") == profile
        and report.get("revision") == revision
        and report.get("worktree") == []
        and isinstance(stages, list)
        and all(isinstance(stage, dict) for stage in stages)
        and [stage.get("name") for stage in stages] == [gate.name for gate in gates]
    ):
        return False
    skipped = [stage for stage in stages if stage.get("status") == "skipped"]
    if not all(stage.get("status") == "passed"
               or (stage.get("status") == "skipped" and stage.get("kind") == "unaffected")
               for stage in stages):
        return False
    if profile != "full":
        return report.get("complete_acceptance") is False and not skipped
    if not skipped:
        return report.get("complete_acceptance") is True
    scope = report.get("scope")
    if (not isinstance(scope, dict) or base is None or scope.get("base") != base
            or "error" in scope
            or scope.get("skipped") != [stage["name"] for stage in skipped]):
        return False
    changed = scope.get("changed")
    if (report.get("complete_acceptance") is not False
            or report.get("affected_acceptance") is not True
            or not isinstance(changed, list)
            or not all(isinstance(path, str) for path in changed)):
        return False
    by_name = {gate.name: gate for gate in gates}
    return all(not verify.affected(by_name[stage["name"]], changed) for stage in skipped)


def load_and_merge_shards(merge_dir, revision, base):
    """Discover shard report.json files under `merge_dir` and merge them."""
    paths = sorted(Path(merge_dir).rglob("report.json"))
    if not paths:
        raise verify.Failure("merge_error", f"no shard reports found under {merge_dir}", incomplete=True)
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    return verify.merge_shard_reports(reports, expected_revision=revision, expected_base=base)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--profile", choices=("core", "full"), required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--base", help="base revision a scoped full run was allowed to skip against")
    parser.add_argument("--pr-head", default="", help="PR head revision when validating a PR test merge commit")
    parser.add_argument("--event-base", default="", help="PR event base revision recorded by GitHub")
    parser.add_argument("--merge-dir", type=Path,
                        help="directory containing downloaded shard report.json files to merge into --report")
    args = parser.parse_args(argv)
    try:
        base = args.base or None
        if args.merge_dir is not None:
            if args.profile != "full":
                raise ValueError("--merge-dir requires --profile full")
            report = load_and_merge_shards(args.merge_dir, args.revision, base)
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        else:
            report = json.loads(args.report.read_text(encoding="utf-8"))
        valid = validate(report, args.profile, args.revision, base)
        if args.profile == "full" and args.pr_head and base is None:
            valid = False
        stages = report.get("stages", [])
        lines = [f"{args.profile} verification: **{report.get('status')}**", "",
                 f"- Tested revision: `{args.revision}`"]
        if args.pr_head:
            lines.append(f"- PR head: `{args.pr_head}`")
        if base:
            lines.append(f"- Tested base: `{base}`")
        if args.event_base:
            lines.append(f"- Event base: `{args.event_base}`")
        has_shards = any(isinstance(stage, dict) and stage.get("shard") for stage in stages)
        if has_shards:
            lines += ["", "| Gate | Shard | Result | Seconds |", "| --- | --- | --- | --- |"]
            lines += [f"| {stage.get('name')} | {stage.get('shard', '')} | {stage.get('status')} | {stage.get('seconds', '')} |"
                      for stage in stages]
        else:
            lines += ["", "| Gate | Result | Seconds |", "| --- | --- | --- |"]
            lines += [f"| {stage.get('name')} | {stage.get('status')} | {stage.get('seconds', '')} |"
                      for stage in stages]
        lines += ["", f"Exact profile and revision check: **{'passed' if valid else 'failed'}**.",
                  "Core checks are partial; only full verification can satisfy merge acceptance."]
        scope = report.get("scope")
        if isinstance(scope, dict) and scope.get("skipped"):
            lines += ["", f"Scoped against `{scope.get('base')}`: skipped "
                      + ", ".join(f"`{name}`" for name in scope["skipped"])
                      + f" ({len(scope.get('changed') or [])} changed files did not affect them)."]
    except (OSError, ValueError, TypeError, AttributeError, verify.Failure) as error:
        valid = False
        lines = [f"{args.profile} verification has no valid complete report: {error}"]
    args.summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Resolve the immutable tested base parent from a checked-out PR merge commit.

GitHub Actions' ``github.event.pull_request.base.sha`` can lag behind ``main``
when a PR has not been synced. GitHub's PR checkout builds an immutable test
merge commit ``HEAD`` whose first parent (``HEAD^1``) is the actual tested
``main`` commit and whose second parent (``HEAD^2``) is the PR head. Scoping
against ``HEAD^1`` (after verifying ``HEAD == revision``, ``HEAD^2 == pr_head``,
and ``event_base`` ancestry) avoids attributing upstream ``main`` commits to the
PR without ever consulting a moving ref like ``origin/main``.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


class ScopeError(ValueError):
    """Raised when the checked-out PR merge commit does not match expectations."""


def _git(repo, *args):
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or f"exit {completed.returncode}"
        raise ScopeError(f"git {' '.join(args)} failed: {detail}")
    return completed.stdout.strip()


def resolve_pr_base(revision, pr_head, event_base=None, *, repo=ROOT):
    """Validate the checked-out PR merge commit and return its tested base parent."""
    if not revision or not pr_head:
        raise ScopeError("both revision and pr_head are required for PR scoping")
    actual_head = _git(repo, "rev-parse", "HEAD")
    if actual_head != revision:
        raise ScopeError(f"checked-out HEAD {actual_head} does not match expected revision {revision}")
    parts = _git(repo, "rev-list", "--parents", "-n", "1", "HEAD").split()
    if len(parts) != 3 or parts[0] != actual_head:
        raise ScopeError(
            f"expected a 2-parent PR test merge commit at HEAD ({actual_head}), "
            f"got {max(0, len(parts) - 1)} parent(s)"
        )
    tested_base, actual_pr_head = parts[1], parts[2]
    if actual_pr_head != pr_head:
        raise ScopeError(
            f"merge commit second parent {actual_pr_head} does not match PR head {pr_head}"
        )
    if event_base:
        check = subprocess.run(
            ["git", "merge-base", "--is-ancestor", event_base, tested_base],
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if check.returncode != 0:
            raise ScopeError(
                f"event base {event_base} is not an ancestor of tested merge parent {tested_base}"
            )
    return {
        "revision": actual_head,
        "tested_base": tested_base,
        "pr_head": actual_pr_head,
        "event_base": event_base or "",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True, help="expected checked-out HEAD SHA")
    parser.add_argument("--pr-head", required=True, help="expected pull_request.head.sha")
    parser.add_argument("--event-base", default="", help="event pull_request.base.sha for ancestry check")
    parser.add_argument("--repo", type=Path, default=ROOT, help="git repository path")
    parser.add_argument("--github-output", type=Path, help="optional GITHUB_OUTPUT file to append keys to")
    args = parser.parse_args(argv)
    try:
        resolved = resolve_pr_base(
            args.revision,
            args.pr_head,
            args.event_base or None,
            repo=args.repo,
        )
    except (ScopeError, OSError) as error:
        print(f"ci_scope[invalid_merge_base]: {error}", file=sys.stderr)
        return 1
    if args.github_output is not None:
        with args.github_output.open("a", encoding="utf-8") as out:
            out.write(f"tested_base={resolved['tested_base']}\n")
            out.write(f"pr_head={resolved['pr_head']}\n")
            out.write(f"event_base={resolved['event_base']}\n")
    print(json.dumps(resolved))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

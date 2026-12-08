"""Core/full boundaries and CI reports must not accept missing evidence."""
import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import verify
from tools import ci_report, ci_scope


class ProfileTests(unittest.TestCase):
    def test_core_needs_only_rust_and_excludes_native_and_coq(self):
        selected = verify.profile_gates("core")
        self.assertEqual([g.name for g in selected], [
            "verifier-core", "docs-check", "compiler-tests", "rust-format", "rust-clippy", "rust-core-tests",
        ])
        self.assertEqual(verify.required_tools(selected, "missing-cc"), ["cargo", "rustc"])
        self.assertTrue(set(g.name for g in selected) < set(g.name for g in verify.profile_gates("full")))
        with patch("verify.GATES", (verify.Gate("full-only", lambda ctx: None),)):
            with self.assertRaises(verify.Failure):
                verify.profile_gates("core")
        with self.assertRaises(ValueError):
            verify.profile_gates("unknown")

    def test_full_cannot_omit_the_aggregate_user_binary_gate(self):
        report = self.report("full")
        gate = next(g for g in verify.profile_gates("full") if g.name == "f0-aggregate-c11")
        self.assertNotIn(gate.name, [g.name for g in verify.profile_gates("core")])
        for path in ("compiler/src/c11_aggregate.cappu",
                     "compiler/fixtures/aggregate-layout/c11.json",
                     "compiler/verify_aggregate_c11.py"):
            with self.subTest(path=path):
                self.assertTrue(verify.affected(gate, [path]))
        self.assertFalse(verify.affected(gate, ["docs/README.md"]))
        report["stages"] = [s for s in report["stages"] if s["name"] != gate.name]
        self.assertFalse(ci_report.validate(report, "full", "tested-sha"))

    def test_full_cannot_omit_resource_frontend_checks(self):
        report = self.report("full")
        gate = next(g for g in verify.profile_gates("full") if g.name == "f0-resource-checks")
        self.assertNotIn(gate.name, [g.name for g in verify.profile_gates("core")])
        self.assertEqual(gate.dependencies, ("release",))
        self.assertEqual(gate.tools, ("cc",))
        self.assertTrue(verify.affected(gate, ["compiler/src/resource_flow.cappu"]))
        self.assertFalse(verify.affected(gate, ["docs/README.md"]))
        report["stages"] = [s for s in report["stages"] if s["name"] != gate.name]
        self.assertFalse(ci_report.validate(report, "full", "tested-sha"))

    def test_cli_defaults_to_core_and_full_requires_explicit_selection(self):
        for flags, expected in [([], "core"), (["--full"], "full"),
                                (["--profile", "full"], "full")]:
            with patch("verify.verify", return_value={"status": "passed"}) as run:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(verify.main(flags), 0)
                self.assertEqual(run.call_args.kwargs["profile"], expected)

    def test_partial_gates_cannot_claim_full_acceptance(self):
        toy = verify.Gate("toy", lambda ctx: None)
        with tempfile.TemporaryDirectory() as tmp:
            with patch("verify.shutil.which", return_value=None), contextlib.redirect_stdout(io.StringIO()):
                report = verify.run_gates(Path(tmp) / "new", gates=(toy,))
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["complete_acceptance"])

    def test_core_failure_and_timeout_are_not_success(self):
        for incomplete, expected in [(False, "failed"), (True, "incomplete")]:
            def fail(ctx):
                raise verify.Failure("timeout" if incomplete else "gate_failure", "test",
                                     incomplete=incomplete)
            with tempfile.TemporaryDirectory() as tmp:
                with patch("verify.shutil.which", return_value=None), contextlib.redirect_stdout(io.StringIO()):
                    report = verify.run_gates(Path(tmp) / "new", gates=(verify.Gate("toy", fail),),
                                              complete_acceptance=False, profile="core")
            self.assertEqual(report["status"], expected)
            self.assertFalse(report["complete_acceptance"])

    def report(self, profile):
        return {"schema": 1, "status": "passed", "profile": profile,
                "revision": "tested-sha", "worktree": [],
                "complete_acceptance": profile == "full",
                "stages": [{"name": g.name, "status": "passed"}
                           for g in verify.profile_gates(profile)]}

    def test_ci_accepts_only_the_exact_profile_and_revision(self):
        for profile in ["core", "full"]:
            report = self.report(profile)
            self.assertTrue(ci_report.validate(report, profile, "tested-sha"))
            mutations = [
                {"profile": "scoped"}, {"revision": "old-sha"}, {"worktree": [" M verify.py"]},
                {"status": "failed"}, {"status": "incomplete"}, {"complete_acceptance": None},
                {"complete_acceptance": profile != "full"}, {"stages": []},
                {"stages": report["stages"][:-1]},
                {"stages": [*report["stages"], report["stages"][0]]},
                {"stages": [*report["stages"][:-1], {"name": "unknown", "status": "passed"}]},
            ]
            for change in mutations:
                with self.subTest(profile=profile, change=change):
                    self.assertFalse(ci_report.validate({**report, **change}, profile, "tested-sha"))
            for status in ["failed", "incomplete"]:
                bad = copy.deepcopy(report)
                bad["stages"][0]["status"] = status
                self.assertFalse(ci_report.validate(bad, profile, "tested-sha"))
        self.assertFalse(ci_report.validate(self.report("core"), "full", "tested-sha"))

    def test_missing_or_malformed_reports_fail_and_leave_a_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            report, summary = Path(tmp) / "report.json", Path(tmp) / "summary.md"
            for content in [None, "{", "null", "[]", json.dumps({"stages": [None]})]:
                if content is not None:
                    report.write_text(content, encoding="utf-8")
                self.assertEqual(ci_report.main([
                    "--report", str(report), "--summary", str(summary),
                    "--profile", "full", "--revision", "tested-sha",
                ]), 1)
                self.assertTrue(summary.read_text(encoding="utf-8"))



class ScopedFullTests(unittest.TestCase):
    """--changed-since may skip only path-scoped gates that no change affects."""

    def gate(self, name):
        return {gate.name: gate for gate in verify.GATES}[name]

    def test_registered_scopes(self):
        scoped = {gate.name: gate.paths for gate in verify.GATES if gate.paths}
        self.assertEqual(set(scoped), {"verifier-tests", "coq-projection", "coq-aggregate", "coq-core"})
        # Every gate that needs Coq is path-scoped, so unaffected runs need no Coq.
        self.assertEqual({gate.name for gate in verify.GATES if "coqc" in gate.tools}, set(scoped))
        for name in ["coq-projection", "coq-aggregate"]:
            self.assertTrue(verify.affected(self.gate(name), ["bootstrap/src/check.rs"]))
            self.assertTrue(verify.affected(self.gate(name), ["Cargo.lock"]))
            self.assertTrue(verify.affected(self.gate(name), [".cargo/config.toml"]))
        self.assertFalse(verify.affected(self.gate("coq-core"), ["bootstrap/src/check.rs"]))

    def test_affected_paths(self):
        coq = self.gate("coq-core")
        self.assertTrue(verify.affected(coq, None))
        self.assertTrue(verify.affected(self.gate("rust-tests"), []))
        self.assertFalse(verify.affected(coq, []))
        self.assertFalse(verify.affected(coq, ["compiler/src/parser.cappu", "docs/ci.md"]))
        self.assertFalse(verify.affected(coq, ["formalities.md", "docs/formal/coq-model.md"]))
        self.assertTrue(verify.affected(coq, ["docs/ci.md", "formal/coq/theories/Core.v"]))
        for machinery in ["verify.py", "tools/ci_report.py", ".github/workflows/full-verification.yml"]:
            self.assertTrue(verify.affected(coq, [machinery]))
        self.assertFalse(verify.affected(coq, ["verify.pyc", "toolsx/a"]))

    def test_docs_only_scope_skips_tool_gates_but_never_non_doc_changes(self):
        for pure_docs in [
            ["docs/ci.md"],
            ["docs/design-discussions.md", "README.md", "AGENTS.md"],
            ["bootstrap/README.md", "compiler/README.md", "formal/README.md"],
        ]:
            with self.subTest(pure_docs=pure_docs):
                self.assertTrue(verify.docs_only(pure_docs))
                to_run, skipped = verify.plan(verify.GATES, pure_docs)
                self.assertEqual([g.name for g in to_run], ["verifier-core", "docs-check", "compiler-tests"])
                self.assertEqual(verify.required_tools(to_run, "gcc"), [])
                self.assertTrue(all(g.tools for g in skipped))
        for non_docs in [
            None,
            [],
            ["docs/ci.md", "bootstrap/src/check.rs"],
            ["docs/script.py"],
            ["tools/README.md"],
            [".github/README.md"],
            ["bootstrap/tests/README.md"],
            ["verify.py"],
        ]:
            with self.subTest(non_docs=non_docs):
                self.assertFalse(verify.docs_only(non_docs))
                self.assertTrue(verify.affected(self.gate("rust-tests"), non_docs))
                self.assertTrue(verify.affected(self.gate("release"), non_docs))
                self.assertTrue(verify.affected(self.gate("f0-lexer"), non_docs))

    def test_registry_rejects_scoped_dependencies_and_bad_paths(self):
        scoped = verify.Gate("scoped", lambda ctx: None, paths=("formal/",))
        tool_gate = verify.Gate("tool", lambda ctx: None, tools=("cargo",))
        for gates in [
            (scoped, verify.Gate("later", lambda ctx: None, dependencies=("scoped",))),
            (tool_gate, verify.Gate("toolfree", lambda ctx: None, dependencies=("tool",))),
            (verify.Gate("bad", lambda ctx: None, paths=("../x",)),),
            (verify.Gate("bad", lambda ctx: None, paths=("",)),),
            (verify.Gate("bad", lambda ctx: None, paths=("/abs",)),),
        ]:
            with self.subTest(gates=[g.name for g in gates]):
                with self.assertRaises(verify.Failure):
                    verify.validate_registry(gates)

    def run_scoped(self, changed, gates):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("verify.shutil.which", return_value=None), \
                    patch("verify.GATES", gates), contextlib.redirect_stdout(io.StringIO()):
                return verify.run_gates(Path(tmp) / "new", gates=gates, profile="full",
                                        scope={"base": "base-sha", "changed": changed})

    def test_skipped_gate_needs_no_tools_and_is_not_complete(self):
        ran = []
        gates = (verify.Gate("always", lambda ctx: ran.append("always")),
                 verify.Gate("proofs", lambda ctx: ran.append("proofs"), tools=("coqc",),
                             paths=("formal/",)))
        report = self.run_scoped(["compiler/a.cappu"], gates)
        self.assertEqual(ran, ["always"])
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["stages"][1], {"name": "proofs", "status": "skipped", "kind": "unaffected"})
        self.assertIn("seconds", report["stages"][0])
        self.assertEqual(report["scope"]["skipped"], ["proofs"])
        self.assertFalse(report["complete_acceptance"])
        self.assertTrue(report["affected_acceptance"])
        # An affected scoped gate still needs its tools: missing coqc is incomplete.
        report = self.run_scoped(["formal/x.v"], gates)
        self.assertEqual(report["status"], "incomplete")
        self.assertFalse(report["affected_acceptance"])
        # Unknown change set (git failure) runs everything.
        report = self.run_scoped(None, gates)
        self.assertEqual(report["status"], "incomplete")

    def test_changed_since_combines_branch_worktree_and_untracked(self):
        answers = {"diff --no-renames --name-only -z base...HEAD": {"a"},
                   "diff --no-renames --name-only -z HEAD": {"b"},
                   "ls-files --others --exclude-standard -z": {"c", "a"}}
        with patch("verify._git_paths", side_effect=lambda *args: answers[" ".join(args)]):
            self.assertEqual(verify.changed_since("base"), (["a", "b", "c"], None))
        with patch("verify._git_paths", side_effect=OSError("bad revision")):
            self.assertEqual(verify.changed_since("base"), (None, "bad revision"))

    def test_cli_scope_requires_full(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            verify.main(["--changed-since", "main"])
        out = io.StringIO()
        with patch("verify.changed_since", return_value=(["docs/ci.md"], None)), \
                contextlib.redirect_stdout(out):
            self.assertEqual(verify.main(["--full", "--changed-since", "main", "--plan"]), 0)
        plan = json.loads(out.getvalue())
        self.assertEqual(plan["run"], ["verifier-core", "docs-check", "compiler-tests"])
        self.assertEqual(plan["tools"], [])
        out = io.StringIO()
        with patch("verify.changed_since", return_value=(["compiler/src/parser.cappu"], None)), \
                contextlib.redirect_stdout(out):
            self.assertEqual(verify.main(["--full", "--changed-since", "main", "--plan"]), 0)
        plan = json.loads(out.getvalue())
        self.assertEqual(plan["skipped"], ["verifier-tests", "coq-projection", "coq-aggregate", "coq-core"])
        self.assertNotIn("coqc", plan["tools"])

    def scoped_report(self, changed=("compiler/src/parser.cappu",)):
        skipped = {"verifier-tests", "coq-projection", "coq-aggregate", "coq-core"}
        return {"schema": 1, "status": "passed", "profile": "full", "revision": "tested-sha",
                "worktree": [], "complete_acceptance": False, "affected_acceptance": True,
                "scope": {"base": "base-sha", "changed": list(changed),
                          "skipped": [g.name for g in verify.GATES if g.name in skipped]},
                "stages": [{"name": g.name, "status": "skipped", "kind": "unaffected"}
                           if g.name in skipped else {"name": g.name, "status": "passed"}
                           for g in verify.profile_gates("full")]}

    def test_ci_accepts_only_justified_skips_against_the_given_base(self):
        report = self.scoped_report()
        self.assertTrue(ci_report.validate(report, "full", "tested-sha", "base-sha"))
        self.assertFalse(ci_report.validate(report, "full", "tested-sha"))
        self.assertFalse(ci_report.validate(report, "full", "tested-sha", "other-sha"))
        for change in [{"complete_acceptance": True}, {"affected_acceptance": None},
                       {"scope": None}, {"scope": {"base": "base-sha", "changed": None}},
                       {"scope": {"base": "base-sha", "changed": [None]}},
                       {"scope": {**report["scope"], "skipped": ["coq-core"]}},
                       {"scope": {**report["scope"], "skipped": []}},
                       {"scope": {**report["scope"], "error": "bad revision"}}]:
            with self.subTest(change=change):
                self.assertFalse(ci_report.validate({**report, **change}, "full", "tested-sha", "base-sha"))
        for changed in [["formal/coq/theories/Core.v"], ["bootstrap/src/check.rs"], ["verify.py"]]:
            with self.subTest(changed=changed):
                self.assertFalse(ci_report.validate(self.scoped_report(changed), "full",
                                                    "tested-sha", "base-sha"))
        wrong_kind = copy.deepcopy(report)
        wrong_kind["stages"][-1]["kind"] = "timeout"
        self.assertFalse(ci_report.validate(wrong_kind, "full", "tested-sha", "base-sha"))
        not_scoped = copy.deepcopy(report)
        not_scoped["stages"][0] = {"name": not_scoped["stages"][0]["name"], "status": "skipped",
                                   "kind": "unaffected"}
        self.assertFalse(ci_report.validate(not_scoped, "full", "tested-sha", "base-sha"))
        core = {**ProfileTests.report(None, "core")}
        core["stages"] = [{**core["stages"][0], "status": "skipped", "kind": "unaffected"}, *core["stages"][1:]]
        self.assertFalse(ci_report.validate(core, "core", "tested-sha", "base-sha"))

        docs_skipped = [g.name for g in verify.GATES if g.tools]
        docs_report = {
            "schema": 1, "status": "passed", "profile": "full", "revision": "tested-sha",
            "worktree": [], "complete_acceptance": False, "affected_acceptance": True,
            "scope": {"base": "base-sha", "changed": ["docs/design-discussions.md"], "skipped": docs_skipped},
            "stages": [{"name": g.name, "status": "skipped", "kind": "unaffected"}
                       if g.name in docs_skipped else {"name": g.name, "status": "passed"}
                       for g in verify.profile_gates("full")],
        }
        self.assertTrue(ci_report.validate(docs_report, "full", "tested-sha", "base-sha"))
        for bad_changed in [["docs/design-discussions.md", "bootstrap/src/check.rs"],
                            ["compiler/src/parser.cappu"], ["docs/helper.py"], ["verify.py"]]:
            with self.subTest(bad_changed=bad_changed):
                bad = copy.deepcopy(docs_report)
                bad["scope"]["changed"] = bad_changed
                self.assertFalse(ci_report.validate(bad, "full", "tested-sha", "base-sha"))


class PrMergeParentScopeTests(unittest.TestCase):
    def _git(self, repo, *args):
        completed = subprocess.run(
            ["git", *args],
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        return completed.stdout.strip()

    def _init_repo(self, repo):
        self._git(repo, "init", "-b", "main")
        self._git(repo, "config", "user.email", "ci-test@example.com")
        self._git(repo, "config", "user.name", "CI Test")
        (repo / "docs").mkdir()
        (repo / "docs" / "guide.md").write_text("base\n", encoding="utf-8")
        self._git(repo, "add", ".")
        self._git(repo, "commit", "-m", "base")
        return self._git(repo, "rev-parse", "HEAD")

    def _commit_file(self, repo, relpath, content, message):
        target = repo / relpath
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        self._git(repo, "add", relpath)
        self._git(repo, "commit", "-m", message)
        return self._git(repo, "rev-parse", "HEAD")

    def test_stale_event_base_scopes_docs_and_coq_against_actual_merge_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            c0 = self._init_repo(repo)
            # Upstream main advances with code + Coq changes after PR branched from c0.
            c1 = self._commit_file(repo, "formal/P1.v", "(* upstream *)\n", "upstream coq")
            self._git(repo, "checkout", "-b", "pr-docs", c0)
            pr_docs = self._commit_file(repo, "docs/guide.md", "updated\n", "docs only")
            # Simulate GitHub PR test merge commit: P1=c1 (actual main), P2=pr_docs.
            self._git(repo, "checkout", "--detach", c1)
            self._git(repo, "merge", "--no-ff", "--no-edit", pr_docs)
            merge_docs = self._git(repo, "rev-parse", "HEAD")

            resolved = ci_scope.resolve_pr_base(merge_docs, pr_docs, c0, repo=repo)
            self.assertEqual(resolved["tested_base"], c1)
            self.assertEqual(resolved["pr_head"], pr_docs)
            self.assertEqual(resolved["event_base"], c0)

            with patch("verify.ROOT", repo):
                changed, error = verify.changed_since(resolved["tested_base"])
            self.assertIsNone(error)
            self.assertEqual(changed, ["docs/guide.md"])
            self.assertTrue(verify.docs_only(changed))

            # Same stale event_base c0, but PR itself touches formal/ -> Coq gates stay active.
            self._git(repo, "checkout", "-b", "pr-coq", c0)
            pr_coq = self._commit_file(repo, "formal/Other.v", "(* pr *)\n", "pr coq")
            self._git(repo, "checkout", "--detach", c1)
            self._git(repo, "merge", "--no-ff", "--no-edit", pr_coq)
            merge_coq = self._git(repo, "rev-parse", "HEAD")

            resolved_coq = ci_scope.resolve_pr_base(merge_coq, pr_coq, c0, repo=repo)
            self.assertEqual(resolved_coq["tested_base"], c1)
            with patch("verify.ROOT", repo):
                changed_coq, error_coq = verify.changed_since(resolved_coq["tested_base"])
            self.assertIsNone(error_coq)
            self.assertEqual(changed_coq, ["formal/Other.v"])
            self.assertTrue(verify.affected(
                next(g for g in verify.GATES if g.name == "coq-core"),
                changed_coq,
            ))

    def test_ci_scope_rejects_non_merge_mismatched_parents_and_bad_event_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            c0 = self._init_repo(repo)
            c1 = self._commit_file(repo, "docs/guide.md", "v2\n", "c1")

            # Non-merge single-parent checkout fails explicitly.
            with self.assertRaises(ci_scope.ScopeError):
                ci_scope.resolve_pr_base(c1, c1, c0, repo=repo)

            # Build a real merge commit, then test mismatched revision / pr_head / event_base.
            self._git(repo, "checkout", "-b", "pr", c0)
            pr_head = self._commit_file(repo, "docs/extra.md", "hi\n", "pr")
            self._git(repo, "checkout", "--detach", c1)
            self._git(repo, "merge", "--no-ff", "--no-edit", pr_head)
            merge_sha = self._git(repo, "rev-parse", "HEAD")

            with self.assertRaises(ci_scope.ScopeError):
                ci_scope.resolve_pr_base("0" * 40, pr_head, c0, repo=repo)
            with self.assertRaises(ci_scope.ScopeError):
                ci_scope.resolve_pr_base(merge_sha, c1, c0, repo=repo)
            with self.assertRaises(ci_scope.ScopeError):
                ci_scope.resolve_pr_base(merge_sha, pr_head, pr_head, repo=repo)
            with self.assertRaises(ci_scope.ScopeError):
                ci_scope.resolve_pr_base(merge_sha, pr_head, "deadbeef", repo=repo)

            # CLI writes GITHUB_OUTPUT on success and returns 1 on failure.
            gh_out = Path(tmp) / "gh_out.txt"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = ci_scope.main([
                    "--revision", merge_sha,
                    "--pr-head", pr_head,
                    "--event-base", c0,
                    "--repo", str(repo),
                    "--github-output", str(gh_out),
                ])
            self.assertEqual(rc, 0)
            self.assertIn(f"tested_base={c1}", gh_out.read_text(encoding="utf-8"))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc_bad = ci_scope.main([
                    "--revision", merge_sha,
                    "--pr-head", c1,
                    "--event-base", c0,
                    "--repo", str(repo),
                ])
            self.assertEqual(rc_bad, 1)

    def test_ci_report_records_revision_pr_head_tested_base_and_event_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "report.json"
            summary_path = Path(tmp) / "summary.md"
            report = ScopedFullTests().scoped_report()
            report["revision"] = "merge-sha"
            report["scope"]["base"] = "tested-base-sha"
            report_path.write_text(json.dumps(report), encoding="utf-8")

            rc = ci_report.main([
                "--report", str(report_path),
                "--summary", str(summary_path),
                "--profile", "full",
                "--revision", "merge-sha",
                "--base", "tested-base-sha",
                "--pr-head", "pr-head-sha",
                "--event-base", "stale-event-base-sha",
            ])
            self.assertEqual(rc, 0)
            summary = summary_path.read_text(encoding="utf-8")
            self.assertIn("Tested revision: `merge-sha`", summary)
            self.assertIn("PR head: `pr-head-sha`", summary)
            self.assertIn("Tested base: `tested-base-sha`", summary)
            self.assertIn("Event base: `stale-event-base-sha`", summary)

            # A PR run missing tested base must fail even if the report claims complete_acceptance.
            full_report = ProfileTests.report(None, "full")
            full_report["revision"] = "merge-sha"
            report_path.write_text(json.dumps(full_report), encoding="utf-8")
            rc_missing = ci_report.main([
                "--report", str(report_path),
                "--summary", str(summary_path),
                "--profile", "full",
                "--revision", "merge-sha",
                "--base", "",
                "--pr-head", "pr-head-sha",
                "--event-base", "stale-event-base-sha",
            ])
            self.assertEqual(rc_missing, 1)


if __name__ == "__main__":
    unittest.main()

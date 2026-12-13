"""Failure paths for the acceptance driver: never turn missing evidence green."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import verify
from compiler import verify_binding, verify_driver, verify_lexer, verify_parser, verify_typed
from tools import f0_diff, quick_check


class EvidenceTests(unittest.TestCase):
    def test_m1_manifest_is_mandatory_and_its_diagnostics_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "base.json"
            m1 = root / "m1.json"
            base.write_text(json.dumps({"cases": []}))
            m1.write_text(json.dumps({"cases": [{
                "name": "m1_bad", "source": "bootstrap/tests/m1/field_leak.cappu",
                "decision": "invalid", "diagnostic": "E3002",
            }]}))
            recorder = Mock(directory=root)
            recorder.run.return_value = "error[E3002]"
            with patch("verify.MANIFEST", base), patch("verify.M1_MANIFEST", m1):
                records = verify.native_acceptance(recorder, "compiler", "cc")
                self.assertEqual([record["name"] for record in records], ["m1_bad"])
                self.assertEqual(recorder.run.call_count, 2)
                recorder.run.return_value = "error[E0002]"
                with self.assertRaises(verify.Failure) as raised:
                    verify.native_acceptance(recorder, "compiler", "cc")
                self.assertEqual(raised.exception.kind, "decision_mismatch")

    def test_fixture_names_must_be_unique_across_both_manifests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base, m1 = root / "base.json", root / "m1.json"
            fixture = {"cases": [{
                "name": "duplicate", "source": "bootstrap/tests/m1/field_leak.cappu",
                "decision": "invalid",
            }]}
            for path in (base, m1):
                path.write_text(json.dumps(fixture))
            recorder = Mock(directory=root)
            with patch("verify.MANIFEST", base), patch("verify.M1_MANIFEST", m1):
                with self.assertRaises(verify.Failure) as raised:
                    verify.native_acceptance(recorder, "compiler", "cc")
            self.assertEqual(raised.exception.kind, "manifest_error")

    def test_missing_tool_is_incomplete_and_persists_a_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "new"
            with patch("verify.shutil.which", return_value=None):
                report = verify.verify(output)
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(report["kind"], "tool_missing")
            self.assertEqual(json.loads((output / "report.json").read_text())["status"], "incomplete")

    def test_nonzero_proof_or_decision_failure_cannot_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 10)
            for kind in ["proof_failure", "decision_mismatch"]:
                with self.assertRaises(verify.Failure) as raised:
                    recorder.run([sys.executable, "-c",
                                  f"print('verification[{kind}]: test'); raise SystemExit(1)"])
                self.assertEqual(raised.exception.kind, kind)
                self.assertFalse(raised.exception.incomplete)
            self.assertTrue(all(command["status"] == "failed" for command in recorder.commands))

    def test_timeout_is_incomplete_and_cannot_count_as_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 0.1)
            with self.assertRaises(verify.Failure) as raised:
                recorder.run([sys.executable, "-c", "import time; time.sleep(10)"], expected=1)
            self.assertTrue(raised.exception.incomplete)
            self.assertEqual(recorder.commands[0]["kind"], "timeout")

    def test_parallel_runs_keep_sequential_records_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 30, jobs=4)
            # Later specs finish first; records and logs must still follow spec order.
            specs = [([sys.executable, "-c", f"import time; time.sleep({0.3 - i * 0.1}); print({i})"], {})
                     for i in range(3)]
            outputs = recorder.run_many(specs)
            self.assertEqual([out.strip() for out in outputs], ["0", "1", "2"])
            self.assertEqual([c["log"] for c in recorder.commands],
                             ["command-000.log", "command-001.log", "command-002.log"])
            for i, command in enumerate(recorder.commands):
                self.assertEqual(command["status"], "passed")
                self.assertEqual(command["command"], [str(arg) for arg in specs[i][0]])
                self.assertEqual((Path(tmp) / "new" / command["log"]).read_text().strip(), str(i))

    def test_parallel_failure_reports_earliest_spec_and_never_passes_unrun_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 30, jobs=2)
            specs = [([sys.executable, "-c", "import time; time.sleep(0.5); raise SystemExit(3)"],
                      {"kind": "native_build_failure"}),
                     ([sys.executable, "-c", "print('verification[decision_mismatch]: x'); raise SystemExit(1)"], {})]
            specs += [([sys.executable, "-c", "import time; time.sleep(0.2)"], {}) for _ in range(6)]
            with self.assertRaises(verify.Failure) as raised:
                recorder.run_many(specs)
            # Both early specs fail; the earliest one in spec order is reported.
            self.assertEqual(raised.exception.kind, "native_build_failure")
            statuses = [c.get("status") for c in recorder.commands]
            self.assertEqual(statuses[:2], ["failed", "failed"])
            self.assertIn("not_run", statuses)
            self.assertTrue(all(status in {"failed", "passed", "not_run"} for status in statuses))

    def test_single_job_runs_sequentially_and_rejects_bad_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 30, jobs=1)
            outputs = recorder.run_many([([sys.executable, "-c", f"print({i})"], {}) for i in range(2)])
            self.assertEqual([out.strip() for out in outputs], ["0", "1"])
        # Pass a mapping instead of patching os.environ: restoring the process
        # environment drops empty variables (for example GIT_CONFIG_VALUE_0)
        # from later native subprocesses on Windows.
        self.assertEqual(verify.default_jobs({"CAPPU_VERIFY_JOBS": "3"}), 3)
        for value in ["many", "0", "-2"]:
            with self.assertRaises(SystemExit):
                verify.default_jobs({"CAPPU_VERIFY_JOBS": value})

    def test_single_job_failure_marks_later_commands_not_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 30, jobs=1)
            specs = [([sys.executable, "-c", "raise SystemExit(3)"], {"kind": "native_build_failure"}),
                     ([sys.executable, "-c", "print(1)"], {})]
            with self.assertRaises(verify.Failure) as raised:
                recorder.run_many(specs)
            self.assertEqual(raised.exception.kind, "native_build_failure")
            self.assertEqual([c.get("status") for c in recorder.commands], ["failed", "not_run"])

    def test_parallel_tasks_merge_records_in_task_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 30, jobs=4)
            recorder.run([sys.executable, "-c", "print('before')"])

            def task(index, delay):
                def run(child):
                    # A nested task tree still yields a deterministic order.
                    child.run([sys.executable, "-c", f"import time; time.sleep({delay}); print({index})"])
                    child.parallel([("inner", lambda grandchild: grandchild.run([sys.executable, "-c", "print('x')"]))])
                    return index
                return run

            # The first task finishes last; its records still come first.
            results = recorder.parallel([("slow", task(0, 0.4)), ("fast", task(1, 0))])
            self.assertEqual(results, [0, 1])
            self.assertEqual([c["log"] for c in recorder.commands],
                             ["command-000.log", "slow-command-000.log", "slow-inner-command-000.log",
                              "fast-command-000.log", "fast-inner-command-000.log"])
            self.assertTrue(all(c["status"] == "passed" for c in recorder.commands))
            self.assertEqual((Path(tmp) / "new" / "slow-command-000.log").read_text().strip(), "0")

    def test_parallel_tasks_finish_and_raise_the_earliest_failure(self):
        for jobs in (1, 4):
            with tempfile.TemporaryDirectory() as tmp:
                recorder = verify.Recorder(Path(tmp) / "new", 30, jobs=jobs)

                def fails(kind, delay):
                    def run(child):
                        child.run([sys.executable, "-c", f"import time; time.sleep({delay}); raise SystemExit(1)"],
                                  kind=kind)
                    return run

                passed = lambda child: child.run([sys.executable, "-c", "print(1)"])
                with self.assertRaises(verify.Failure) as raised:
                    recorder.parallel([("a", passed), ("b", fails("first", 0.3)), ("c", fails("second", 0))])
                self.assertEqual(raised.exception.kind, "first")
                # Every task ran to completion and kept its records.
                self.assertEqual([c["status"] for c in recorder.commands], ["passed", "failed", "failed"])

    def test_gate_graph_runs_ready_gates_concurrently_and_reports_in_registry_order(self):
        import threading, time
        spans, lock = {}, threading.Lock()

        def gate(name, delay=0.0, fail=False, **options):
            def run(ctx):
                start = time.monotonic()
                ctx.recorder.run([sys.executable, "-c", f"import time; time.sleep({delay})"])
                with lock:
                    spans[name] = (start, time.monotonic())
                if fail:
                    raise verify.Failure("gate_failure", name)
            return verify.Gate(name, run, **options)

        gates = [
            gate("cargo-a", 0.3, tools=("cargo",)),
            gate("cargo-b", 0.3, tools=("cargo",)),
            gate("base"),
            gate("left", 0.4, dependencies=("base",)),
            gate("right", 0.4, dependencies=("base",)),
            gate("broken", fail=True),
            gate("after-broken", dependencies=("broken",)),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            recorder = verify.Recorder(Path(tmp) / "new", 30, jobs=8)
            report = {"stages": []}
            with contextlib.redirect_stdout(io.StringIO()):
                verify.run_gate_graph(gates, [], recorder, report, Path("cappu"), "cc")
        statuses = {stage["name"]: stage["status"] for stage in report["stages"]}
        self.assertEqual([stage["name"] for stage in report["stages"]], [g.name for g in gates])
        self.assertEqual(statuses, {"cargo-a": "passed", "cargo-b": "passed", "base": "passed",
                                    "left": "passed", "right": "passed", "broken": "failed",
                                    "after-broken": "incomplete"})
        self.assertEqual(report["stages"][-1]["kind"], "dependency_not_passed")
        self.assertNotIn("after-broken", spans)
        overlap = lambda x, y: spans[x][0] < spans[y][1] and spans[y][0] < spans[x][1]
        self.assertTrue(overlap("left", "right"))
        self.assertFalse(overlap("cargo-a", "cargo-b"))
        self.assertGreaterEqual(spans["left"][0], spans["base"][1])
        # Commands follow registry order, one child prefix per gate.
        self.assertEqual([c["log"] for c in recorder.commands],
                         [f"{g.name}-command-000.log" for g in gates if g.name != "after-broken"])

    def test_old_evidence_directory_cannot_be_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileExistsError):
                verify.Recorder(Path(tmp), 10)

    def test_unexecuted_or_failed_gates_are_not_success(self):
        self.assertEqual(verify.overall([]), "incomplete")
        self.assertEqual(verify.overall([{"status": "passed"}, {"status": "incomplete"}]), "incomplete")
        self.assertEqual(verify.overall([{"status": "failed"}, {"status": "incomplete"}]), "failed")

    def test_f0_lexer_gate_rejects_missing_required_inputs(self):
        fixtures = {
            "schema": 1, "component": "lexer", "status": "active",
            "cases": [{"id": "C01", "component": "lexer"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lexer.json").write_text(json.dumps(fixtures), encoding="utf-8")
            with patch.object(verify_lexer, "FIXTURES_DIR", root):
                with self.assertRaises(verify_lexer.LexerFailure) as raised:
                    verify_lexer.fixtures("lexer")
        self.assertEqual(raised.exception.kind, "manifest_error")

    def test_f0_fixtures_reject_cross_manifest_duplicate_ids(self):
        lexer = {
            "schema": 1, "component": "lexer", "status": "active",
            "cases": [{"id": cid, "component": "lexer"} for cid in sorted(verify_lexer.REQUIRED["lexer"])],
        }
        parser = {
            "schema": 1, "component": "parser", "status": "active",
            "cases": [{"id": "C01", "component": "parser"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lexer.json").write_text(json.dumps(lexer), encoding="utf-8")
            (root / "parser.json").write_text(json.dumps(parser), encoding="utf-8")
            with patch.object(verify_lexer, "FIXTURES_DIR", root):
                with self.assertRaises(verify_lexer.LexerFailure) as raised:
                    verify_lexer.fixtures("lexer")
        self.assertEqual(raised.exception.kind, "manifest_error")
        self.assertIn("duplicate", str(raised.exception))

    def test_f0_fixtures_reject_mismatched_component_entry(self):
        lexer = {
            "schema": 1, "component": "lexer", "status": "active",
            "cases": [{"id": "C01", "component": "parser"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lexer.json").write_text(json.dumps(lexer), encoding="utf-8")
            with patch.object(verify_lexer, "FIXTURES_DIR", root):
                with self.assertRaises(verify_lexer.LexerFailure) as raised:
                    verify_lexer.fixtures("lexer")
        self.assertEqual(raised.exception.kind, "manifest_error")

    def test_f0_split_manifests_load_all_components_without_duplicates(self):
        counts = {comp: len(verify_lexer.fixtures(comp)) for comp in ("lexer", "parser", "binding", "typed")}
        self.assertEqual(counts, {"lexer": 38, "parser": 60, "binding": 76, "typed": 77})

    def test_gate_registry_validation_rejects_invalid_definitions(self):
        noop = lambda ctx: None
        bad_registries = [
            (),
            (verify.Gate("dup", noop), verify.Gate("dup", noop)),
            (verify.Gate("child", noop, dependencies=("later",)), verify.Gate("later", noop)),
            (verify.Gate("bad-lane", noop, lanes=("z",)),),
            (verify.Gate("bad-tool", noop, tools=("llvm",)),),
        ]
        for registry in bad_registries:
            with self.subTest(registry=registry):
                with self.assertRaises(verify.Failure) as raised:
                    verify.validate_registry(registry)
                self.assertEqual(raised.exception.kind, "registry_error")

    def test_resolve_gates_pulls_dependencies_in_canonical_order(self):
        self.assertEqual(
            [g.name for g in verify.resolve_gates(names=("f0-typed",))],
            ["release", "f0-typed"],
        )
        self.assertEqual(
            [g.name for g in verify.resolve_gates(lanes=("a",))],
            ["compiler-tests", "release", "f0-lexer", "f0-parser", "f0-binding", "f0-typed", "f0-analysis-scale", "f0-driver", "f0-origins", "f0-c11", "f0-control", "f0-aggregate-c11", "f0-resource-frontend", "f0-resource-analysis", "f0-resource-flow", "f0-diff"],
        )
        self.assertEqual(
            [g.name for g in verify.resolve_gates(lanes=("b",))],
            ["rust-format", "rust-clippy", "rust-core-tests", "rust-tests", "release", "native-fixtures", "stage0-interface"],
        )
        self.assertEqual(
            [g.name for g in verify.resolve_gates(lanes=("c",))],
            ["verifier-core", "docs-check", "tools-tests", "verifier-tests", "release", "f0-module-graph", "f0-interface", "f0-diff", "f0-multifile-build", "coq-projection", "coq-aggregate", "coq-core"],
        )
        with self.assertRaises(ValueError):
            verify.resolve_gates(lanes=("z",))
        with self.assertRaises(ValueError):
            verify.resolve_gates(names=("nonexistent-gate",))

    def test_quick_check_marks_report_partial_and_scopes_required_tools(self):
        ran = []
        fake_gate = verify.Gate(
            name="toy-rust",
            run=lambda ctx: ran.append(ctx.binary.name),
            lanes=("b",),
            tools=("cargo",),
        )
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "quick"
            fake_which = lambda tool: f"/bin/{tool}" if tool in {"cargo", "git"} else None
            with patch("verify.shutil.which", side_effect=fake_which), contextlib.redirect_stdout(io.StringIO()):
                report = verify.run_gates(
                    output,
                    gates=(fake_gate,),
                    complete_acceptance=False,
                    selection={"lanes": ["b"], "gates": [], "resolved": ["toy-rust"]},
                )
            self.assertEqual(report["status"], "passed")
            self.assertEqual(report["mode"], "quick")
            self.assertFalse(report["complete_acceptance"])
            self.assertEqual(report["selection"]["resolved"], ["toy-rust"])
            self.assertEqual(len(ran), 1)

            missing_output = Path(tmp) / "quick-missing"
            with patch("verify.shutil.which", return_value=None), contextlib.redirect_stdout(io.StringIO()):
                missing_report = verify.run_gates(
                    missing_output,
                    gates=(fake_gate,),
                    complete_acceptance=False,
                )
            self.assertEqual(missing_report["status"], "incomplete")
            self.assertEqual(missing_report["kind"], "tool_missing")
            self.assertFalse(missing_report["complete_acceptance"])

    def test_quick_check_cli_requires_lane_or_gate(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exited:
            quick_check.main([])
        self.assertEqual(exited.exception.code, 2)

    def test_f0_diff_generator_is_deterministic_and_verdicts_catch_mismatches(self):
        c1 = f0_diff.ProgramGenerator(42).corpus(10)
        c2 = f0_diff.ProgramGenerator(42).corpus(10)
        self.assertEqual(c1, c2)
        self.assertEqual(len(c1), len(f0_diff.CURATED_EDGE_CASES) + 10)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = [("ok", "fn main() {}"), ("bad", "fn main() -> i32 { return true; }")]
            verdict = lambda p: "accepted" if p.stem == "ok" else "rejected"
            summary = f0_diff.run_verdicts(cases, verdict, verdict, root / "pass")
            self.assertEqual({key: summary[key] for key in ("total", "accepted", "rejected")},
                             {"total": 2, "accepted": 1, "rejected": 1})
            self.assertEqual([case["status"] for case in summary["cases"]], ["passed", "passed"])
            with self.assertRaises(f0_diff.DiffFailure) as mismatch:
                f0_diff.run_verdicts(cases, verdict, lambda _: "accepted", root / "mismatch")
            self.assertEqual(mismatch.exception.kind, "differential_mismatch")
            with self.assertRaises(f0_diff.DiffFailure) as degenerate:
                f0_diff.run_verdicts([("ok", "fn main() {}")], lambda _: "accepted", lambda _: "accepted", root / "deg")
            self.assertEqual(degenerate.exception.kind, "degenerate_corpus")
            with self.assertRaises(f0_diff.DiffFailure) as unsupported:
                f0_diff.run_verdicts([("u", "fn main() {}")], lambda _: "unsupported", lambda _: "accepted", root / "unsup")
            self.assertEqual(unsupported.exception.kind, "unsupported_in_diff_corpus")

    def test_f0_lexer_checks_observed_byte_spans_and_unicode_columns(self):
        case = {"id": "C03", "expected": {
            "tokens": ["x"], "eof_byte_offset": 8,
            "positions": [{"text": "x", "byte_offset": 7, "line": 1, "column": 6}],
        }}
        token = {"token": {"kind": 1, "start": 7, "end": 8},
                 "position": {"byte_offset": 7, "line": 1, "column": 6}, "byte": 0, "length": 0, "digest": 0}
        output = {"status": "returned", "value": {
            "failure": {"None": True}, "observed": {"Some": {
                "count": 1, "eof": {"byte_offset": 8, "line": 1, "column": 7}, "t0": token,
            }},
        }}
        data = "/*夏*/x".encode("utf-8")
        verify_lexer.check_output(case, data, output)
        token["position"]["column"] = 8
        with self.assertRaises(verify_lexer.LexerFailure) as raised:
            verify_lexer.check_output(case, data, output)
        self.assertEqual(raised.exception.kind, "outcome_mismatch")
        # A byte literal must report its decoded value (L92).
        token["position"]["column"] = 6
        # It must be a real integer, not a bool or float equal to it.
        for wrong in (1, False, 0.0, None):
            token["byte"] = wrong
            with self.assertRaises(verify_lexer.LexerFailure) as raised:
                verify_lexer.check_output(case, data, output)
            self.assertEqual(raised.exception.kind, "outcome_mismatch")
        del token["byte"]
        with self.assertRaises(verify_lexer.LexerFailure) as raised:
            verify_lexer.check_output(case, data, output)
        self.assertEqual(raised.exception.kind, "outcome_mismatch")
        token["byte"] = 0
        verify_lexer.check_output(case, data, output)
        # Byte string length and digest (D058) are integers, zero for other tokens.
        for field in ("length", "digest"):
            for wrong in (1, False, None):
                token[field] = wrong
                with self.assertRaises(verify_lexer.LexerFailure) as raised:
                    verify_lexer.check_output(case, data, output)
                self.assertEqual(raised.exception.kind, "outcome_mismatch")
            token[field] = 0
        verify_lexer.check_output(case, data, output)

    def test_f0_parser_rejects_unreferenced_ast_records(self):
        case = {"id": "C17", "expected": {"functions": []}}
        tree = dict.fromkeys(verify_parser.ARENAS, 0)
        output = {"status": "returned", "value": {"tree": {"Some": tree}, "failure": {"None": True}}}
        verify_parser.check_output(case, b"", output)
        tree.update(links=1, l0=0)
        with self.assertRaises(verify_lexer.LexerFailure) as raised:
            verify_parser.check_output(case, b"", output)
        self.assertEqual(raised.exception.kind, "outcome_mismatch")
        self.assertIn("unreferenced AST records", str(raised.exception))
        self.assertEqual(verify.overall([{"status": "passed"}]), "passed")

    def test_f0_driver_rejects_duplicate_or_out_of_range_expression_indices(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tree.json"
            expression = [0, 0, 0, None, 0, 0, [0, 0]]
            for expressions in ([expression, expression], [[1, *expression[1:]]]):
                with self.subTest(expressions=expressions):
                    path.write_text(json.dumps([[], [], [], [], expressions, []]), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "expression index"):
                        verify_driver.read_tree(path)

    def test_f0_binding_gate_rejects_unobserved_parameter_records(self):
        case = {"id": "C32", "expected": {"functions": [], "bindings": [], "order": []}}
        output = {"status": "returned", "value": {
            "data": {"Some": {"functions": 0, "parameters": 1, "bindings": 0, "source_length": 0}},
            "failure": {"None": True},
        }}
        with self.assertRaisesRegex(verify_lexer.LexerFailure, "table sizes differ"):
            verify_binding.check_output(case, b"", output)

    def test_f0_serialized_integer_must_match_its_source_token(self):
        tree = dict.fromkeys(verify_parser.ARENAS, 0)
        for invalid in [2, True, 1.0]:
            with self.subTest(invalid=invalid):
                tree.update(expressions=1, e0={"Some": {
                    "kind": 1, "integer": invalid,
                    "token": {"Some": {"kind": 2, "start": 0, "end": 3}},
                }})
                with self.assertRaisesRegex(ValueError, "serialized integer"):
                    verify_parser.AstReader(b"001", tree).expression(0)

    def test_f0_typed_ir_cannot_return_an_undefined_value(self):
        data = {
            "nodes": 1, "steps": 1, "functions": 1, "parameters": 0, "links": 0,
            "labels": 0, "bits": 64,
            "f0": {"name": {"start": 0, "end": 4}, "parameters": {"start": 0, "count": 0}, "result_type": 1},
            "n0": {"kind": 1, "type_id": 1, "start": 6, "end": 7},
            "s0": {"op": 5, "node": 0, "function": 0, "label": 0, "byte_offset": 0},
        }
        with self.assertRaisesRegex(ValueError, "invalid return value"):
            verify_typed.validate(data, b"return1")

    def test_f0_typed_ir_cannot_claim_an_out_of_range_constant_is_u8(self):
        data = {
            "nodes": 1, "steps": 0, "functions": 0, "parameters": 0, "links": 0,
            "labels": 0, "bits": 64,
            "n0": {"kind": 1, "type_id": 3, "start": 0, "end": 3},
        }
        with self.assertRaisesRegex(ValueError, "outside its chosen type"):
            verify_typed.validate(data, b"256")


if __name__ == "__main__":
    unittest.main()

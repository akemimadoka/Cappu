"""Differential testing gate: compare Stage 0 and native F0 B02 verdicts.

Generates a deterministic seeded corpus of scalar programs (valid programs and
mutated ill-typed / malformed programs) plus curated boundary cases, compiles
the Cappu F0 B02 scalar analyzer once into a standalone native binary, and
verifies that Stage 0 (`cappu check`) and native F0 (`typed::analyze`) agree on
every accept/reject verdict.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import verify_lexer
import verify

DEFAULT_SEED = 20261202
DEFAULT_COUNT = 120
DEFAULT_FUEL = 3_000_000

INT_TYPES = ("i32", "u8", "u32", "usize")
VALUE_TYPES = (*INT_TYPES, "bool")
RETURN_TYPES = (*VALUE_TYPES, "void")
ARITH_OPS = ("+", "-", "*", "/", "%")
ORDER_OPS = ("<", "<=", ">", ">=")
EQ_OPS = ("==", "!=")
LOGIC_OPS = ("&&", "||")

VALID_LITERALS = {
    "u8": ("0", "1", "42", "255"),
    "i32": ("0", "1", "7", "2147483647"),
    "u32": ("0", "1", "256", "4294967295"),
    "usize": ("0", "1", "4294967296", "18446744073709551615"),
}

OUT_OF_RANGE_LITERALS = {
    "u8": ("256", "999"),
    "i32": ("2147483648", "4294967296"),
    "u32": ("4294967296", "18446744073709551616"),
    "usize": ("18446744073709551616",),
}

HARNESS_SOURCE = """import compiler::source as text;
import compiler::typed as typed;

struct Outcome { stage: u8, phase: u8, code: u8 }

fn finish(stage: u8, phase: u8, code: u8) -> Outcome {
    io_set_exit(stage);
    return Outcome { stage: stage, phase: phase, code: code };
}

fn main() -> Outcome {
    let mut bytes = vec_new::<u8>();
    let status = io_read_input(&mut bytes);
    if status != 0 { return finish(1, 0, status); }
    match text::from_bytes(bytes) {
        Err(_) => { return finish(2, 0, 1); },
        Ok(source) => {
            match typed::analyze(source, 64) {
                Err(error) => { return finish(3, error.phase, error.code); },
                Ok(_) => { return finish(0, 0, 0); },
            };
        },
    };
}
"""

CURATED_EDGE_CASES = (
    ("empty", ""),
    ("void_empty", "fn main() {}"),
    ("forward_call_chain",
     "fn main() -> u8 { return mid(1); }\n"
     "fn mid(x: u8) -> u8 { return leaf(x + 254); }\n"
     "fn leaf(y: u8) -> u8 { return y; }\n"),
    ("u8_max_boundary", "fn f(a: u8) -> u8 { return a + 255; }\n"),
    ("u8_overflow_literal", "fn f(a: u8) -> u8 { return a + 256; }\n"),
    ("i32_max_boundary", "fn f() -> i32 { return 2147483647; }\n"),
    ("i32_overflow_literal", "fn f() -> i32 { return 2147483648; }\n"),
    ("u32_max_boundary", "fn f(a: u32) -> u32 { return a + 4294967295; }\n"),
    ("u32_overflow_literal", "fn f(a: u32) -> u32 { return a + 4294967296; }\n"),
    ("usize_max_boundary", "fn f(a: usize) -> usize { return a + 18446744073709551615; }\n"),
    ("usize_overflow_literal", "fn f(a: usize) -> usize { return a + 18446744073709551616; }\n"),
    ("short_circuit_valid",
     "fn f(x: i32) -> bool { return (x == 0) || ((10 / x) > 1); }\n"),
    ("unreachable_type_error",
     "fn f() -> i32 { return 1; return true; }\n"),
    ("nested_block_return",
     "fn f(x: u32) -> u32 { { return x + 1; } }\n"),
    ("missing_return",
     "fn f(x: i32) -> i32 { x + 1; }\n"),
    ("mixed_int_types",
     "fn f(a: u8, b: u32) -> bool { return a == b; }\n"),
    ("bool_arith_error",
     "fn f(a: bool) -> bool { return a + true; }\n"),
    ("void_return_value_error",
     "fn f() { return 1; }\n"),
    ("duplicate_param_error",
     "fn f(x: i32, x: i32) -> i32 { return x; }\n"),
    ("call_param_error",
     "fn f(x: i32) -> i32 { return x(1); }\n"),
)


class DiffFailure(ValueError):
    def __init__(self, kind, message):
        self.kind = kind
        super().__init__(message)


def classify_stage0(exit_code, output, diagnostic):
    if exit_code == 0 and not diagnostic and re.fullmatch(r"checked [0-9]+ functions\s*", output):
        return "accepted"
    if exit_code == 1 and not output and re.search(r"error\[E(?:0001|[123][0-9]{3})\]", diagnostic):
        return "rejected"
    if exit_code == 2 and not output and "error[E0002]" in diagnostic:
        return "unsupported"
    raise DiffFailure("execution_failure", "Stage 0 did not return a valid static-check result")


def _unique_fields(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def classify_f0(exit_code, output, diagnostic):
    if exit_code == 3 and "error[E4004]" in diagnostic:
        raise verify.Failure("execution_fuel_exhausted", "F0 checker exhausted execution fuel", incomplete=True)
    if diagnostic:
        raise DiffFailure("execution_failure", "F0 checker produced a runtime diagnostic")
    try:
        data = json.loads(output, object_pairs_hook=_unique_fields)
        if not isinstance(data, dict) or set(data) != {
            "status", "value", "issued", "consumed", "capabilities_consumed", "choices_used",
        }:
            raise ValueError("unknown outcome shape")
        if data["status"] != "returned" or type(data["choices_used"]) is not int or data["choices_used"] != 0:
            raise ValueError("checker did not return normally without choices")
        if any(data[name] != [] for name in ("issued", "consumed", "capabilities_consumed")):
            raise ValueError("unexpected resource events in scalar checker")
        value = data["value"]
        if not isinstance(value, dict) or set(value) != {"stage", "phase", "code"}:
            raise ValueError("missing checker stage/phase/code")
        if any(type(v) is not int or not 0 <= v <= 255 for v in value.values()):
            raise ValueError("checker fields must be u8 integers")
    except (ValueError, TypeError, KeyError) as error:
        raise DiffFailure("protocol_failure", f"invalid F0 checker JSON: {error}") from error
    stage, phase, code = (value[k] for k in ("stage", "phase", "code"))
    if exit_code != stage:
        raise DiffFailure("protocol_failure", "F0 exit code disagrees with the returned stage")
    if (stage, phase, code) == (0, 0, 0):
        return "accepted"
    if stage == 1 and phase == 0:
        raise verify.Failure("input_io_failure", f"F0 input operation failed: {code}", incomplete=True)
    if stage == 3:
        if (phase, code) in {(1, 7), (1, 37), (1, 51), (2, 7)}:
            raise verify.Failure("allocation_failure", "F0 analysis allocation failed", incomplete=True)
        if (phase, code) == (1, 38):
            raise verify.Failure("profile_limit", "F0 parser nesting limit exceeded", incomplete=True)
        # B01 wraps parser codes with +32, which wraps lexer codes with +16.
        # Allocation, limits and internal/target failures are deliberately absent.
        language_codes = {1: {1, 2, 3, 4, 5, 6, 8, 33, 34, 35, 49, 50},
                          2: {1, 2, 3, 4, 5, 6, 8}}
        if code in language_codes.get(phase, set()):
            return "rejected"
    raise DiffFailure("protocol_failure", f"unexpected F0 static-check result: {value}")


def _digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


class ProgramGenerator:
    """Deterministic generator for the Stage 0 / F0 B02 common scalar subset."""

    def __init__(self, seed):
        self.rng = random.Random(seed)

    def _expr(self, target_ty, env, callees, depth):
        if depth <= 0 or self.rng.random() < 0.35:
            return self._atom(target_ty, env, callees)
        if target_ty == "bool":
            choice = self.rng.choice(("logic", "order", "eq", "call_or_atom"))
            if choice == "logic":
                op = self.rng.choice(LOGIC_OPS)
                left = self._expr("bool", env, callees, depth - 1)
                right = self._expr("bool", env, callees, depth - 1)
                return f"({left} {op} {right})"
            if choice == "order":
                ity = self.rng.choice(INT_TYPES)
                op = self.rng.choice(ORDER_OPS)
                left = self._expr(ity, env, callees, depth - 1)
                right = self._expr(ity, env, callees, depth - 1)
                return f"({left} {op} {right})"
            if choice == "eq":
                ety = self.rng.choice(VALUE_TYPES)
                op = self.rng.choice(EQ_OPS)
                left = self._expr(ety, env, callees, depth - 1)
                right = self._expr(ety, env, callees, depth - 1)
                return f"({left} {op} {right})"
            return self._atom("bool", env, callees)
        if target_ty in INT_TYPES:
            choice = self.rng.choice(("arith", "paren", "call_or_atom"))
            if choice == "arith":
                op = self.rng.choice(ARITH_OPS)
                left = self._expr(target_ty, env, callees, depth - 1)
                right = self._expr(target_ty, env, callees, depth - 1)
                return f"({left} {op} {right})"
            if choice == "paren":
                return f"({self._expr(target_ty, env, callees, depth - 1)})"
            return self._atom(target_ty, env, callees)
        return self._atom(target_ty, env, callees)

    def _atom(self, target_ty, env, callees):
        matching_vars = [name for name, ty in env if ty == target_ty]
        matching_calls = [fn for fn in callees if fn["ret"] == target_ty]
        options = []
        if matching_vars:
            options.append("var")
        if matching_calls:
            options.append("call")
        if target_ty == "bool" or target_ty in INT_TYPES:
            options.append("lit")
        pick = self.rng.choice(options)
        if pick == "var":
            return self.rng.choice(matching_vars)
        if pick == "call":
            callee = self.rng.choice(matching_calls)
            args = [self._atom(pty, env, []) for _, pty in callee["params"]]
            return f"{callee['name']}({', '.join(args)})"
        if target_ty == "bool":
            return self.rng.choice(("true", "false"))
        return self.rng.choice(VALID_LITERALS[target_ty])

    def _mutate_expr(self, target_ty, env, callees):
        kind = self.rng.choice((
            "wrong_type", "mixed_int", "bool_arith", "oob_int", "unknown_name", "bad_call",
        ))
        if kind == "wrong_type":
            other = self.rng.choice([t for t in VALUE_TYPES if t != target_ty])
            return self._atom(other, env, callees)
        if kind == "mixed_int":
            t1, t2 = self.rng.sample(INT_TYPES, 2)
            v1 = next((n for n, t in env if t == t1), None)
            v2 = next((n for n, t in env if t == t2), None)
            if v1 and v2:
                return f"({v1} + {v2})"
            return f"(true + {self.rng.choice(VALID_LITERALS['i32'])})"
        if kind == "bool_arith":
            return "(true + false)"
        if kind == "oob_int":
            if target_ty in OUT_OF_RANGE_LITERALS:
                return self.rng.choice(OUT_OF_RANGE_LITERALS[target_ty])
            return "(2147483648 == 0)"
        if kind == "unknown_name":
            return "missing_var"
        if callees:
            callee = self.rng.choice(callees)
            return f"{callee['name']}({', '.join(['1'] * (len(callee['params']) + 1))})"
        if env:
            return f"{env[0][0]}(1)"
        return "1(2)"

    def generate_one(self, index):
        fn_count = self.rng.randint(1, 4)
        # Create an acyclic dependency order, then shuffle declaration order to
        # exercise forward calls.
        order = list(range(fn_count))
        self.rng.shuffle(order)
        rank = {fn_idx: pos for pos, fn_idx in enumerate(order)}

        sigs = []
        for fn_idx in range(fn_count):
            name = "main" if fn_idx == fn_count - 1 and self.rng.random() < 0.5 else f"f{fn_idx}"
            param_count = self.rng.randint(0, 3)
            params = [(f"p{j}", self.rng.choice(VALUE_TYPES)) for j in range(param_count)]
            ret = self.rng.choice(RETURN_TYPES)
            sigs.append({"name": name, "params": params, "ret": ret, "rank": rank[fn_idx]})

        inject_bug = self.rng.random() < 0.5
        bug_target = self.rng.randrange(fn_count) if inject_bug else -1
        bug_kind = self.rng.choice((
            "expr_bug", "missing_return", "void_value_return",
            "unreachable_bug", "dup_param", "dup_fn",
        )) if inject_bug else None

        lines = []
        for idx, sig in enumerate(sigs):
            callees = [other for other in sigs if other["rank"] > sig["rank"]]
            params = list(sig["params"])
            if idx == bug_target and bug_kind == "dup_param":
                params = [("p0", "i32"), ("p0", "i32")]
            param_str = ", ".join(f"{n}: {t}" for n, t in params)
            ret_str = "" if sig["ret"] == "void" else f" -> {sig['ret']}"

            stmts = []
            # Optional expression statement
            if self.rng.random() < 0.5:
                ety = self.rng.choice(VALUE_TYPES)
                stmts.append(f"{self._expr(ety, params, callees, 1)};")

            if idx == bug_target and bug_kind == "missing_return" and sig["ret"] != "void":
                stmts.append(f"{self._expr(sig['ret'], params, callees, 1)};")
            elif idx == bug_target and bug_kind == "void_value_return" and sig["ret"] == "void":
                stmts.append("return 1;")
            elif idx == bug_target and bug_kind == "expr_bug":
                if sig["ret"] == "void":
                    stmts.append(f"{self._mutate_expr('i32', params, callees)};")
                    stmts.append("return;")
                else:
                    stmts.append(f"return {self._mutate_expr(sig['ret'], params, callees)};")
            else:
                if sig["ret"] == "void":
                    if self.rng.random() < 0.6:
                        stmts.append("return;")
                else:
                    expr = self._expr(sig["ret"], params, callees, 2)
                    ret_stmt = f"return {expr};"
                    if self.rng.random() < 0.3:
                        stmts.append(f"{{ {ret_stmt} }}")
                    else:
                        stmts.append(ret_stmt)

            if idx == bug_target and bug_kind == "unreachable_bug":
                stmts.append("return true + 1;")

            body = " ".join(stmts)
            lines.append(f"fn {sig['name']}({param_str}){ret_str} {{ {body} }}")
            if idx == bug_target and bug_kind == "dup_fn":
                lines.append(f"fn {sig['name']}() {{}}")

        return f"gen_{index:04d}", "\n".join(lines) + "\n"

    def corpus(self, count):
        cases = list(CURATED_EDGE_CASES)
        for i in range(count):
            cases.append(self.generate_one(i))
        return cases


def build_f0_checker(recorder, binary, cc, work_dir):
    """Compile the Cappu F0 B02 scalar analyzer once as a standalone binary."""
    harness_dir = work_dir / "harness"
    harness_dir.mkdir()
    (harness_dir / "main.cappu").write_text(HARNESS_SOURCE, encoding="utf-8", newline="\n")
    manifest = harness_dir / "cappu.toml"
    manifest.write_text(
        '[modules]\nmain = "main.cappu"\n[dependencies]\ncompiler = '
        + json.dumps(verify_lexer.COMPILER_MANIFEST.as_posix(), ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    suffix = ".exe" if os.name == "nt" else ""
    built = harness_dir / ("f0-diff-checker" + suffix)
    recorder.run([binary, "build", manifest, "-o", built, "--cc", cc], kind="native_build_failure")
    if not built.is_file() or not built.with_suffix(".c").is_file():
        raise DiffFailure("artifact_failure", "missing native artifacts for f0-diff-checker")
    standalone = work_dir / "standalone"
    standalone.mkdir()
    copied = standalone / built.name
    shutil.copy2(built, copied)
    return copied, built.with_suffix(".c")


def run_verdicts(cases, stage0_check, f0_check, work_dir):
    """Compare Stage 0 and F0 verdicts across all cases.

    `stage0_check(path)` returns "accepted" | "rejected" | "unsupported".
    `f0_check(path)` returns "accepted" | "rejected".
    """
    accepted = rejected = 0
    corpus_dir = work_dir / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    mismatches, records, names = [], [], set()
    try:
        for name, source in cases:
            if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in names:
                raise DiffFailure("corpus_error", f"invalid or duplicate case name: {name}")
            names.add(name)
            path = corpus_dir / f"{name}.cappu"
            path.write_text(source, encoding="utf-8", newline="\n")
            item = {"name": name, "source": path.relative_to(work_dir).as_posix(),
                    "source_sha256": verify.digest(path), "status": "incomplete"}
            records.append(item)
            try:
                s0 = stage0_check(path)
                item["stage0"] = s0
                if s0 == "unsupported":
                    raise DiffFailure("unsupported_in_diff_corpus", f"{name}: Stage 0 reported unsupported")
                if s0 not in {"accepted", "rejected"}:
                    raise DiffFailure("protocol_failure", f"{name}: unknown Stage 0 verdict {s0!r}")
                f0 = f0_check(path)
                item["f0"] = f0
                if f0 not in {"accepted", "rejected"}:
                    raise DiffFailure("protocol_failure", f"{name}: unknown F0 verdict {f0!r}")
                if s0 != f0:
                    item.update(status="failed", kind="differential_mismatch")
                    mismatches.append(item)
                    continue
                item["status"] = "passed"
                if s0 == "accepted":
                    accepted += 1
                else:
                    rejected += 1
            except (verify.Failure, DiffFailure) as error:
                item.update(status="incomplete" if getattr(error, "incomplete", False) else "failed",
                            kind=error.kind, error=str(error))
                raise
        if mismatches:
            first = mismatches[0]
            raise DiffFailure("differential_mismatch", f"{len(mismatches)} verdict mismatches; first={first['name']}")
        if accepted == 0 or rejected == 0:
            raise DiffFailure("degenerate_corpus", f"need accepted and rejected cases; got {accepted}/{rejected}")
    finally:
        (work_dir / "cases.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    return {"total": len(cases), "accepted": accepted, "rejected": rejected, "cases": records}



def accept(recorder, binary, cc, *, seed=DEFAULT_SEED, count=DEFAULT_COUNT, fuel=DEFAULT_FUEL):
    if type(count) is not int or count < 0 or type(fuel) is not int or fuel <= 0:
        raise DiffFailure("configuration_error", "count must be nonnegative and fuel must be positive")
    work_dir = recorder.directory / "f0-diff"
    work_dir.mkdir()
    checker, c_source = build_f0_checker(recorder, binary, cc, work_dir)
    cases = ProgramGenerator(seed).corpus(count)
    isolated_env = {**os.environ, "PATH": ""}
    observations = {}

    def recorded(command, path, label, allowed, *, cwd=ROOT, env=None):
        index = len(recorder.commands)
        try:
            output = recorder.run(command, expected=allowed, cwd=cwd, env=env,
                                  kind="execution_failure", separate_stderr=True)
        finally:
            if len(recorder.commands) > index:
                record = recorder.commands[index]
                observations.setdefault(path.stem, {})[label] = {
                    "exit": record.get("exit"), "status": record["status"],
                    "stdout_log": record["log"], "stderr_log": record["stderr_log"],
                }
        record = recorder.commands[index]
        diagnostic = (recorder.directory / record["stderr_log"]).read_text(encoding="utf-8", errors="replace")
        return record["exit"], output, diagnostic

    def stage0_check(path):
        return classify_stage0(*recorded([binary, "check", path], path, "stage0", (0, 1, 2)))

    def f0_check(path):
        return classify_f0(*recorded([checker, "--input", path, "--fuel", fuel], path, "f0", (0, 1, 2, 3),
                                     cwd=checker.parent, env=isolated_env))

    controls = []
    try:
        summary = run_verdicts(cases, stage0_check, f0_check, work_dir)
        # The old gate counted this real runtime exit as a language rejection.
        # Keep actual negative controls beside the normal corpus on every run.
        control_source = work_dir / "corpus/u8_overflow_literal.cappu"
        for label, options, expected_kind in [
            ("fuel-control", ["--fuel", "1"], "execution_fuel_exhausted"),
            ("allocation-control", ["--heap-budget", "0"], "input_io_failure"),
        ]:
            result = recorded([checker, "--input", control_source, *options], control_source,
                              label, (0, 1, 2, 3), cwd=checker.parent, env=isolated_env)
            try:
                verdict = classify_f0(*result)
            except verify.Failure as error:
                if not error.incomplete or error.kind != expected_kind:
                    raise
                controls.append({"name": label, "status": "passed", "result": "incomplete",
                                 "kind": error.kind, "source_sha256": verify.digest(control_source)})
            else:
                raise DiffFailure("fault_control_failure", f"{label} became a static verdict: {verdict}")
    finally:
        (work_dir / "commands.json").write_text(json.dumps(observations, indent=2) + "\n", encoding="utf-8")
    corpus_digest = _digest_bytes("\n---\n".join(f"{name}\n{src}" for name, src in cases).encode("utf-8"))
    return {
        "status": "passed", "scope": "static-verdicts", "seed": seed, "fuel": fuel,
        "generated_count": count, "curated_count": len(CURATED_EDGE_CASES),
        "corpus_sha256": corpus_digest, "checker_sha256": verify_lexer.digest(checker),
        "c_sha256": verify_lexer.digest(c_source), "commands": observations,
        "fault_controls": controls, **summary,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--fuel", type=int, default=DEFAULT_FUEL)
    parser.add_argument("--cappu", type=Path, help="existing stage 0 binary; otherwise build release")
    parser.add_argument("--output", type=Path, help="new retained evidence directory")
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args(argv)
    if args.count < 0 or args.fuel <= 0 or args.timeout <= 0:
        parser.error("count must be nonnegative; fuel and timeout must be positive")
    def run(ctx):
        binary = args.cappu
        if binary is None:
            ctx.recorder.run(["cargo", "build", "--release", "--offline", "--bin", "cappu"])
            binary = ROOT / "build/stage0/release" / ("cappu.exe" if os.name == "nt" else "cappu")
        ctx.report["f0_diff"] = accept(ctx.recorder, binary.resolve(), ctx.cc,
                                     seed=args.seed, count=args.count, fuel=args.fuel)
    gate = verify.Gate("f0-diff", run, tools=("cc",) + (() if args.cappu else ("cargo", "rustc")))
    directory = args.output or ROOT / "build/verification" / uuid.uuid4().hex
    try:
        report = verify.run_gates(directory.resolve(), args.timeout, gates=(gate,), complete_acceptance=False)
    except (OSError, ValueError) as error:
        print(f"verification[incomplete]: {error}", file=sys.stderr)
        return 2
    print(f"F0 differential check {report['status']} (scoped): {directory.resolve() / 'report.json'}")
    return {"passed": 0, "failed": 1, "incomplete": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())

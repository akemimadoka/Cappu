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
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import verify_lexer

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
            }
        },
    }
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
    accepted = 0
    rejected = 0
    corpus_dir = work_dir / "corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    mismatches = []
    for name, source in cases:
        path = corpus_dir / f"{name}.cappu"
        path.write_text(source, encoding="utf-8", newline="\n")
        s0 = stage0_check(path)
        if s0 == "unsupported":
            raise DiffFailure(
                "unsupported_in_diff_corpus",
                f"{name}: Stage 0 reported unsupported (exit 2) for generated case\n{source}",
            )
        f0 = f0_check(path)
        if s0 != f0:
            mismatches.append({"name": name, "stage0": s0, "f0": f0, "source": source})
            continue
        if s0 == "accepted":
            accepted += 1
        else:
            rejected += 1
    if mismatches:
        first = mismatches[0]
        raise DiffFailure(
            "differential_mismatch",
            f"{len(mismatches)} verdict mismatch(es); first={first['name']} "
            f"(stage0={first['stage0']}, f0={first['f0']}):\n{first['source']}",
        )
    if accepted == 0 or rejected == 0:
        raise DiffFailure(
            "degenerate_corpus",
            f"differential corpus must contain both accepted and rejected cases "
            f"(got accepted={accepted}, rejected={rejected})",
        )
    return {"total": len(cases), "accepted": accepted, "rejected": rejected}


def accept(recorder, binary, cc, *, seed=DEFAULT_SEED, count=DEFAULT_COUNT, fuel=DEFAULT_FUEL):
    work_dir = recorder.directory / "f0-diff"
    work_dir.mkdir()
    checker, c_source = build_f0_checker(recorder, binary, cc, work_dir)
    cases = ProgramGenerator(seed).corpus(count)
    isolated_env = {**os.environ, "PATH": ""}

    def stage0_check(path):
        result = subprocess.run(
            [str(binary), "check", str(path)],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
        )
        if result.returncode == 0:
            return "accepted"
        if result.returncode == 1:
            return "rejected"
        if result.returncode == 2:
            return "unsupported"
        raise DiffFailure("execution_failure", f"Stage 0 unexpected exit {result.returncode} on {path.name}")

    def f0_check(path):
        result = subprocess.run(
            [str(checker), "--input", str(path), "--fuel", str(fuel)],
            cwd=checker.parent, env=isolated_env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
        )
        if result.returncode == 0:
            return "accepted"
        if result.returncode in (2, 3):
            return "rejected"
        raise DiffFailure(
            "execution_failure",
            f"F0 checker unexpected exit {result.returncode} on {path.name}: "
            f"{result.stdout.decode('utf-8', errors='replace')}",
        )

    summary = run_verdicts(cases, stage0_check, f0_check, work_dir)
    corpus_digest = _digest_bytes(
        "\n---\n".join(f"{name}\n{src}" for name, src in cases).encode("utf-8")
    )
    return {
        "status": "passed",
        "seed": seed,
        "generated_count": count,
        "curated_count": len(CURATED_EDGE_CASES),
        "corpus_sha256": corpus_digest,
        "checker_sha256": verify_lexer.digest(checker),
        "c_sha256": verify_lexer.digest(c_source),
        **summary,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="RNG seed for generated corpus")
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT, help="number of generated programs")
    parser.add_argument("--cappu", type=Path, help="path to stage 0 cappu binary")
    parser.add_argument("--cc", default=os.environ.get("CC", "gcc" if os.name == "nt" else "cc"))
    args = parser.parse_args(argv)
    import verify
    binary = args.cappu or (ROOT / "build/stage0/release" / ("cappu.exe" if os.name == "nt" else "cappu"))
    with tempfile.TemporaryDirectory(prefix="cappu-f0-diff-") as tmp:
        recorder = verify.Recorder(Path(tmp) / "run", timeout=120)
        result = accept(recorder, binary.resolve(), args.cc, seed=args.seed, count=args.count)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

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

from compiler import f0_build, verify_lexer
import verify

DEFAULT_SEED = 20261202
DEFAULT_COUNT = 120
DEFAULT_MULTIFILE_COUNT = 24
DEFAULT_FUEL = 3_000_000
DEFAULT_MULTIFILE_FUEL = 50_000_000
BUILD_DRIVER_MANIFEST = ROOT / "compiler" / "build-driver" / "cappu.toml"
MULTIFILE_LANGUAGE_CODES = frozenset({1, 1001, 1002, 1010, 1011, 1012, 2001})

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

type Outcome = { stage: u8, phase: u8, code: u8 };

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


def classify_stage0(exit_code, output, diagnostic, *, multifile=False):
    pattern = r"checked [0-9]+ functions in [0-9]+ modules\s*" if multifile else r"checked [0-9]+ functions\s*"
    if exit_code == 0 and not diagnostic and re.fullmatch(pattern, output):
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


def classify_f0_multifile(exit_code, output, diagnostic):
    if exit_code == 3 and "error[E4004]" in diagnostic:
        raise verify.Failure("execution_fuel_exhausted", "F0 multifile checker exhausted execution fuel", incomplete=True)
    if diagnostic:
        raise DiffFailure("execution_failure", "F0 multifile checker produced a runtime diagnostic")
    try:
        data = json.loads(output, object_pairs_hook=_unique_fields)
        if not isinstance(data, dict) or set(data) != {
            "status", "value", "issued", "consumed", "capabilities_consumed", "choices_used",
        }:
            raise ValueError("unknown outcome shape")
        if data["status"] != "returned" or type(data["choices_used"]) is not int or data["choices_used"] != 0:
            raise ValueError("multifile checker did not return normally without choices")
        if any(data[name] != [] for name in ("issued", "consumed", "capabilities_consumed")):
            raise ValueError("unexpected resource events in multifile checker")
        value = data["value"]
        expected_fields = {"stage", "ok", "code", "reason", "line", "column", "modules", "functions", "interfaces"}
        if not isinstance(value, dict) or set(value) != expected_fields:
            raise ValueError("missing multifile checker fields")
        if type(value["ok"]) is not bool:
            raise ValueError("multifile checker ok must be bool")
        for field in ("stage", "code", "reason", "line", "column", "modules", "functions", "interfaces"):
            if type(value[field]) is not int or value[field] < 0:
                raise ValueError(f"multifile checker {field} must be non-negative int")
    except (ValueError, TypeError, KeyError) as error:
        raise DiffFailure("protocol_failure", f"invalid F0 multifile checker JSON: {error}") from error
    stage, ok, code, reason = value["stage"], value["ok"], value["code"], value["reason"]
    if stage == 1 and exit_code == 11:
        raise verify.Failure("input_io_failure", f"F0 multifile input operation failed: {code}", incomplete=True)
    if stage == 4 and exit_code == 14:
        raise verify.Failure("output_io_failure", f"F0 multifile output operation failed: {code}", incomplete=True)
    if stage != 0:
        raise DiffFailure("protocol_failure", f"unexpected F0 multifile stage/exit: stage={stage}, exit={exit_code}")
    if ok:
        if code == 0 and exit_code == 0:
            return "accepted"
        raise DiffFailure("protocol_failure", f"F0 multifile ok=true disagrees with code={code}/exit={exit_code}")
    if code == 2 and exit_code == 2:
        return "unsupported"
    if code == 1 and reason in {18, 99} and exit_code == 1:
        raise verify.Failure("allocation_failure", "F0 multifile analysis allocation failed", incomplete=True)
    if exit_code == 1 and code in MULTIFILE_LANGUAGE_CODES:
        return "rejected"
    raise DiffFailure("protocol_failure", f"unexpected F0 multifile static-check result: {value} (exit={exit_code})")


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


CURATED_MULTIFILE_CASES = (
    ("mf_d053_omitted_as", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\nutil = "util.cappu"\n',
        "util.cappu": "pub fn add(a: i32, b: i32) -> i32 { return a + b; }\n",
        "main.cappu": "import root::util;\nfn main() -> i32 { return util::add(1, 2); }\n",
    }),
    ("mf_d053_item_import", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\nutil = "util.cappu"\n',
        "util.cappu": (
            "pub fn add(a: i32, b: i32) -> i32 { return a + b; }\n"
            "pub fn sub(a: i32, b: i32) -> i32 { return a - b; }\n"
        ),
        "main.cappu": (
            "import root::util::{add, sub as minus,};\n"
            "fn main() -> i32 { return add(10, minus(5, 2)); }\n"
        ),
    }),
    ("mf_d053_mixed_qual_and_item", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\nutil = "util.cappu"\n',
        "util.cappu": (
            "pub fn inc(x: u32) -> u32 { return x + 1; }\n"
            "pub fn dbl(x: u32) -> u32 { return x + x; }\n"
        ),
        "main.cappu": (
            "import root::util as u;\n"
            "import root::util::{dbl};\n"
            "fn main() -> i32 { let v: u32 = u::inc(dbl(4)); if v == 9 { return 0; } return 1; }\n"
        ),
    }),
    ("mf_diamond_packages", {
        "cappu.toml": (
            '[modules]\nmain = "main.cappu"\n'
            '[dependencies]\ndep_a = "dep_a/cappu.toml"\ndep_b = "dep_b/cappu.toml"\n'
        ),
        "dep_a/cappu.toml": '[modules]\ncore = "core.cappu"\n[dependencies]\ndep_c = "../dep_c/cappu.toml"\n',
        "dep_b/cappu.toml": '[modules]\ncore = "core.cappu"\n[dependencies]\ndep_c = "../dep_c/cappu.toml"\n',
        "dep_c/cappu.toml": '[modules]\nbase = "base.cappu"\n',
        "dep_c/base.cappu": "pub fn seed() -> i32 { return 7; }\n",
        "dep_a/core.cappu": "import dep_c::base;\npub fn left(x: i32) -> i32 { return base::seed() + x; }\n",
        "dep_b/core.cappu": "import dep_c::base::{seed as s};\npub fn right(x: i32) -> i32 { return s() * x; }\n",
        "main.cappu": (
            "import dep_a::core as a;\n"
            "import dep_b::core::{right};\n"
            "fn main() -> i32 { return a::left(2) + right(3); }\n"
        ),
    }),
    ("mf_private_item_rejected", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\nutil = "util.cappu"\n',
        "util.cappu": "fn secret() -> i32 { return 42; }\n",
        "main.cappu": "import root::util::{secret};\nfn main() -> i32 { return secret(); }\n",
    }),
    ("mf_private_qual_call_rejected", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\nutil = "util.cappu"\n',
        "util.cappu": "fn secret() -> i32 { return 42; }\n",
        "main.cappu": "import root::util;\nfn main() -> i32 { return util::secret(); }\n",
    }),
    ("mf_item_local_collision", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\nutil = "util.cappu"\n',
        "util.cappu": "pub fn add(a: i32, b: i32) -> i32 { return a + b; }\n",
        "main.cappu": (
            "import root::util::{add};\n"
            "fn add() -> i32 { return 1; }\n"
            "fn main() -> i32 { return 0; }\n"
        ),
    }),
    ("mf_item_alias_collision", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\na = "a.cappu"\nb = "b.cappu"\n',
        "a.cappu": "pub fn f() -> i32 { return 1; }\n",
        "b.cappu": "pub fn g() -> i32 { return 2; }\n",
        "main.cappu": (
            "import root::a::{f as dup};\n"
            "import root::b::{g as dup};\n"
            "fn main() -> i32 { return dup(); }\n"
        ),
    }),
    ("mf_module_alias_collision", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\na = "a.cappu"\nb = "b.cappu"\n',
        "a.cappu": "pub fn f() -> i32 { return 1; }\n",
        "b.cappu": "pub fn g() -> i32 { return 2; }\n",
        "main.cappu": (
            "import root::a as m;\n"
            "import root::b as m;\n"
            "fn main() -> i32 { return m::f(); }\n"
        ),
    }),
    ("mf_missing_imported_item", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\nutil = "util.cappu"\n',
        "util.cappu": "pub fn present() -> i32 { return 1; }\n",
        "main.cappu": "import root::util::{missing};\nfn main() -> i32 { return missing(); }\n",
    }),
    ("mf_import_cycle_rejected", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\na = "a.cappu"\nb = "b.cappu"\n',
        "a.cappu": "import root::b;\npub fn f() -> i32 { return b::g(); }\n",
        "b.cappu": "import root::a;\npub fn g() -> i32 { return a::f(); }\n",
        "main.cappu": "import root::a;\nfn main() -> i32 { return a::f(); }\n",
    }),
    ("mf_cross_module_type_mismatch", {
        "cappu.toml": '[modules]\nmain = "main.cappu"\nutil = "util.cappu"\n',
        "util.cappu": "pub fn add(a: i32, b: i32) -> i32 { return a + b; }\n",
        "main.cappu": "import root::util::{add};\nfn main() -> i32 { return add(true, 1); }\n",
    }),
)


class MultiFileGenerator:
    """Deterministic generator for Stage 0 / F0 multi-file & D053 import differential projects."""

    def __init__(self, seed):
        self.rng = random.Random(seed ^ 0x5A5A5A5A)

    def _lit(self, ty):
        if ty == "bool":
            return self.rng.choice(("true", "false"))
        return self.rng.choice(VALID_LITERALS[ty][:3])

    def _wrong_type_lit(self, ty):
        other = self.rng.choice([t for t in VALUE_TYPES if t != ty])
        return self._lit(other)

    def _make_import_and_call(self, mod_path, mod_last, fn_name, args_str, style, local_alias):
        if style == "explicit_as":
            return f"import {mod_path} as {local_alias};", f"{local_alias}::{fn_name}({args_str})"
        if style == "omitted_as":
            return f"import {mod_path};", f"{mod_last}::{fn_name}({args_str})"
        if style == "item_direct":
            trail = "," if self.rng.random() < 0.5 else ""
            return f"import {mod_path}::{{{fn_name}{trail}}};", f"{fn_name}({args_str})"
        trail = "," if self.rng.random() < 0.5 else ""
        return f"import {mod_path}::{{{fn_name} as {local_alias}{trail}}};", f"{local_alias}({args_str})"

    def generate_one(self, index):
        topology = self.rng.choice(("two_mod", "three_chain", "two_pkg", "diamond_pkg"))
        inject_bug = self.rng.random() < 0.5
        bug_kind = self.rng.choice((
            "private_call",
            "missing_item",
            "item_collision_fn",
            "item_collision_import",
            "alias_collision",
            "arg_type_mismatch",
            "arg_arity_mismatch",
            "return_type_mismatch",
            "import_cycle",
        )) if inject_bug else None

        t1 = self.rng.choice(VALUE_TYPES)
        t2 = self.rng.choice(INT_TYPES)
        ret_ty = self.rng.choice(VALUE_TYPES)
        style = self.rng.choice(("explicit_as", "omitted_as", "item_direct", "item_rename"))
        if bug_kind == "missing_item":
            style = self.rng.choice(("item_direct", "item_rename"))

        leaf_vis = "" if bug_kind == "private_call" else "pub "
        leaf_ret_expr = self._lit(ret_ty)
        leaf_fn = (
            f"{leaf_vis}fn helper(a: {t1}, b: {t2}) -> {ret_ty} {{\n"
            f"    let _ = a;\n"
            f"    let _ = b;\n"
            f"    return {leaf_ret_expr};\n"
            f"}}\n"
            f"pub fn extra() -> i32 {{ return 3; }}\n"
        )

        call_args = [self._lit(t1), self._lit(t2)]
        if bug_kind == "arg_type_mismatch":
            call_args[0] = self._wrong_type_lit(t1)
        elif bug_kind == "arg_arity_mismatch":
            call_args.append(self._lit(t2))
        args_str = ", ".join(call_args)

        target_fn_name = "no_such_fn" if bug_kind == "missing_item" else "helper"
        ret_check = (
            f"let res: {ret_ty} = {{call}};\n"
            f"    let _ = res;\n"
            f"    return 0;"
        )
        if bug_kind == "return_type_mismatch":
            wrong_ty = self.rng.choice([t for t in VALUE_TYPES if t != ret_ty])
            ret_check = (
                f"let res: {wrong_ty} = {{call}};\n"
                f"    let _ = res;\n"
                f"    return 0;"
            )

        files = {}
        if topology == "two_mod":
            imp, call_expr = self._make_import_and_call(
                "root::lib", "lib", target_fn_name, args_str, style, "m_lib",
            )
            extra_imports = []
            extra_fns = []
            if bug_kind == "item_collision_fn":
                imp = "import root::lib::{helper};"
                call_expr = f"helper({args_str})"
                extra_fns.append("fn helper() -> i32 { return 1; }")
            elif bug_kind == "item_collision_import":
                imp = "import root::lib::{helper as dup};"
                extra_imports.append("import root::lib::{extra as dup};")
                call_expr = f"dup({args_str})"
            elif bug_kind == "alias_collision":
                imp = "import root::lib as m;"
                extra_imports.append("import root::lib as m;")
                call_expr = f"m::helper({args_str})"
            if bug_kind == "import_cycle":
                leaf_fn = "import root::main;\n" + leaf_fn
            files["cappu.toml"] = '[modules]\nmain = "main.cappu"\nlib = "lib.cappu"\n'
            files["lib.cappu"] = leaf_fn
            body = ret_check.format(call=call_expr)
            files["main.cappu"] = "\n".join(
                [imp, *extra_imports, *extra_fns, f"fn main() -> i32 {{\n    {body}\n}}"]
            ) + "\n"
        elif topology == "three_chain":
            imp_mid, call_mid = self._make_import_and_call(
                "root::leaf", "leaf", target_fn_name, args_str, style, "m_leaf",
            )
            mid_style = self.rng.choice(("explicit_as", "omitted_as", "item_direct", "item_rename"))
            imp_main, call_main = self._make_import_and_call(
                "root::mid", "mid", "forward", "", mid_style, "m_mid",
            )
            extra_imports = []
            extra_fns = []
            if bug_kind == "item_collision_fn":
                imp_main = "import root::mid::{forward};"
                call_main = "forward()"
                extra_fns.append("fn forward() -> i32 { return 1; }")
            elif bug_kind == "item_collision_import":
                imp_mid = "import root::leaf::{helper as dup};"
                extra_imports.append("import root::leaf::{extra as dup};")
                call_mid = f"dup({args_str})"
            elif bug_kind == "alias_collision":
                imp_main = "import root::mid as m;"
                extra_imports.append("import root::leaf as m;")
                call_main = "m::forward()"
            if bug_kind == "import_cycle":
                leaf_fn = "import root::mid;\n" + leaf_fn
            files["cappu.toml"] = '[modules]\nmain = "main.cappu"\nmid = "mid.cappu"\nleaf = "leaf.cappu"\n'
            files["leaf.cappu"] = leaf_fn
            mid_body = ret_check.format(call=call_mid)
            mid_imports = [imp_mid, *extra_imports] if bug_kind == "item_collision_import" else [imp_mid]
            main_imports = [imp_main] if bug_kind == "item_collision_import" else [imp_main, *extra_imports]
            files["mid.cappu"] = "\n".join([*mid_imports, f"pub fn forward() -> i32 {{\n    {mid_body}\n}}"]) + "\n"
            files["main.cappu"] = "\n".join(
                [*main_imports, *extra_fns, f"fn main() -> i32 {{ return {call_main}; }}"]
            ) + "\n"
        elif topology == "two_pkg":
            imp, call_expr = self._make_import_and_call(
                "dep_a::core", "core", target_fn_name, args_str, style, "m_core",
            )
            extra_imports = []
            extra_fns = []
            if bug_kind == "item_collision_fn":
                imp = "import dep_a::core::{helper};"
                call_expr = f"helper({args_str})"
                extra_fns.append("fn helper() -> i32 { return 1; }")
            elif bug_kind == "item_collision_import":
                imp = "import dep_a::core::{helper as dup};"
                extra_imports.append("import dep_a::core::{extra as dup};")
                call_expr = f"dup({args_str})"
            elif bug_kind == "alias_collision":
                imp = "import dep_a::core as m;"
                extra_imports.append("import dep_a::core as m;")
                call_expr = f"m::helper({args_str})"
            if bug_kind == "import_cycle":
                files["dep_a/cappu.toml"] = '[modules]\ncore = "core.cappu"\n[dependencies]\nback = "../cappu.toml"\n'
                leaf_fn = "import back::main;\n" + leaf_fn
            else:
                files["dep_a/cappu.toml"] = '[modules]\ncore = "core.cappu"\n'
            files["cappu.toml"] = '[modules]\nmain = "main.cappu"\n[dependencies]\ndep_a = "dep_a/cappu.toml"\n'
            files["dep_a/core.cappu"] = leaf_fn
            body = ret_check.format(call=call_expr)
            files["main.cappu"] = "\n".join(
                [imp, *extra_imports, *extra_fns, f"fn main() -> i32 {{\n    {body}\n}}"]
            ) + "\n"
        else:
            # 4-package diamond: root -> dep_a, dep_b -> dep_c
            imp_a, call_a = self._make_import_and_call(
                "dep_c::base", "base", target_fn_name, args_str, style, "c_base",
            )
            b_style = self.rng.choice(("explicit_as", "omitted_as", "item_direct", "item_rename"))
            imp_b, call_b = self._make_import_and_call(
                "dep_c::base", "base", "extra", "", b_style, "c_ext",
            )
            extra_imports = []
            extra_fns = []
            if bug_kind == "item_collision_fn":
                imp_a = "import dep_c::base::{helper};"
                call_a = f"helper({args_str})"
                extra_fns.append("fn helper() -> i32 { return 1; }")
            elif bug_kind == "item_collision_import":
                imp_a = "import dep_c::base::{helper as dup};"
                extra_imports.append("import dep_c::base::{extra as dup};")
                call_a = f"dup({args_str})"
            elif bug_kind == "alias_collision":
                imp_a = "import dep_c::base as m;"
                extra_imports.append("import dep_c::base as m;")
                call_a = f"m::helper({args_str})"
            if bug_kind == "import_cycle":
                files["dep_c/cappu.toml"] = '[modules]\nbase = "base.cappu"\n[dependencies]\nback = "../dep_a/cappu.toml"\n'
                leaf_fn = "import back::left;\n" + leaf_fn
            else:
                files["dep_c/cappu.toml"] = '[modules]\nbase = "base.cappu"\n'
            files["cappu.toml"] = (
                '[modules]\nmain = "main.cappu"\n'
                '[dependencies]\ndep_a = "dep_a/cappu.toml"\ndep_b = "dep_b/cappu.toml"\n'
            )
            files["dep_a/cappu.toml"] = '[modules]\nleft = "left.cappu"\n[dependencies]\ndep_c = "../dep_c/cappu.toml"\n'
            files["dep_b/cappu.toml"] = '[modules]\nright = "right.cappu"\n[dependencies]\ndep_c = "../dep_c/cappu.toml"\n'
            files["dep_c/base.cappu"] = leaf_fn
            a_body = ret_check.format(call=call_a)
            files["dep_a/left.cappu"] = "\n".join(
                [imp_a, *extra_imports, *extra_fns, f"pub fn run_left() -> i32 {{\n    {a_body}\n}}"]
            ) + "\n"
            files["dep_b/right.cappu"] = f"{imp_b}\npub fn run_right() -> i32 {{ return {call_b}; }}\n"
            files["main.cappu"] = (
                "import dep_a::left;\n"
                "import dep_b::right::{run_right};\n"
                "fn main() -> i32 { return left::run_left() + run_right(); }\n"
            )

        return f"mf_gen_{index:04d}", files

    def corpus(self, count):
        cases = list(CURATED_MULTIFILE_CASES)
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


def build_f0_multifile_checker(recorder, binary, cc, work_dir):
    """Compile the Cappu F0 A5.3 multi-file build-driver once as a standalone binary."""
    driver_dir = work_dir / "multifile-driver"
    driver_dir.mkdir()
    suffix = ".exe" if os.name == "nt" else ""
    built = driver_dir / ("f0-multifile-diff-driver" + suffix)
    recorder.run(
        [binary, "build", BUILD_DRIVER_MANIFEST, "-o", built, "--cc", cc, *verify_lexer.QUERY_BUILD],
        kind="native_build_failure",
    )
    if not built.is_file() or not built.with_suffix(".c").is_file():
        raise DiffFailure("artifact_failure", "missing native artifacts for f0-multifile-diff-driver")
    standalone = work_dir / "multifile-standalone"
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


def run_multifile_verdicts(cases, stage0_check, f0_check, work_dir):
    """Compare Stage 0 and F0 multi-file build-driver static verdicts across projects."""
    accepted = rejected = 0
    corpus_dir = work_dir / "multifile-corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    mismatches, records, names = [], [], set()
    try:
        for name, files in cases:
            if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in names:
                raise DiffFailure("corpus_error", f"invalid or duplicate multifile case name: {name}")
            names.add(name)
            proj_dir = corpus_dir / name
            proj_dir.mkdir(parents=True, exist_ok=False)
            for rel, content in sorted(files.items()):
                file_path = proj_dir / rel
                file_path.parent.mkdir(parents=True, exist_ok=True)
                file_path.write_text(content, encoding="utf-8", newline="\n")
            manifest = proj_dir / "cappu.toml"
            project_blob = "\n---\n".join(f"{rel}\n{files[rel]}" for rel in sorted(files)).encode("utf-8")
            item = {
                "name": name,
                "manifest": manifest.relative_to(work_dir).as_posix(),
                "project_sha256": _digest_bytes(project_blob),
                "status": "incomplete",
            }
            records.append(item)
            try:
                s0 = stage0_check(name, manifest)
                item["stage0"] = s0
                if s0 == "unsupported":
                    raise DiffFailure("unsupported_in_diff_corpus", f"{name}: Stage 0 reported unsupported")
                if s0 not in {"accepted", "rejected"}:
                    raise DiffFailure("protocol_failure", f"{name}: unknown Stage 0 verdict {s0!r}")
                f0 = f0_check(name, manifest)
                item["f0"] = f0
                if f0 == "unsupported":
                    raise DiffFailure("unsupported_in_diff_corpus", f"{name}: F0 reported unsupported")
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
            raise DiffFailure(
                "differential_mismatch",
                f"{len(mismatches)} multifile verdict mismatches; first={first['name']}",
            )
        if accepted == 0 or rejected == 0:
            raise DiffFailure(
                "degenerate_corpus",
                f"need accepted and rejected multifile cases; got {accepted}/{rejected}",
            )
    finally:
        (work_dir / "multifile-cases.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    return {"total": len(cases), "accepted": accepted, "rejected": rejected, "cases": records}


def accept(
    recorder,
    binary,
    cc,
    *,
    seed=DEFAULT_SEED,
    count=DEFAULT_COUNT,
    multifile_count=DEFAULT_MULTIFILE_COUNT,
    fuel=DEFAULT_FUEL,
    multifile_fuel=DEFAULT_MULTIFILE_FUEL,
):
    if (
        type(count) is not int or count < 0
        or type(multifile_count) is not int or multifile_count < 0
        or type(fuel) is not int or fuel <= 0
        or type(multifile_fuel) is not int or multifile_fuel <= 0
    ):
        raise DiffFailure("configuration_error", "counts must be nonnegative and fuel budgets must be positive")
    work_dir = recorder.directory / "f0-diff"
    work_dir.mkdir()
    checker, c_source = build_f0_checker(recorder, binary, cc, work_dir)
    mf_driver, mf_c_source = build_f0_multifile_checker(recorder, binary, cc, work_dir)
    mf_driver_sha = verify_lexer.digest(mf_driver)
    mf_tool_fp = f"f0-diff-a5.3@{mf_driver_sha[:12]}"

    cases = ProgramGenerator(seed).corpus(count)
    mf_cases = MultiFileGenerator(seed).corpus(multifile_count)
    isolated_env = {**os.environ, "PATH": ""}
    observations = {}

    def recorded(command, case_key, label, allowed, *, cwd=ROOT, env=None):
        index = len(recorder.commands)
        try:
            output = recorder.run(command, expected=allowed, cwd=cwd, env=env,
                                  kind="execution_failure", separate_stderr=True)
        finally:
            if len(recorder.commands) > index:
                record = recorder.commands[index]
                observations.setdefault(case_key, {})[label] = {
                    "exit": record.get("exit"), "status": record["status"],
                    "stdout_log": record["log"], "stderr_log": record["stderr_log"],
                }
        record = recorder.commands[index]
        diagnostic = (recorder.directory / record["stderr_log"]).read_text(encoding="utf-8", errors="replace")
        return record["exit"], output, diagnostic

    def stage0_check(path):
        return classify_stage0(*recorded([binary, "check", path], path.stem, "stage0", (0, 1, 2)))

    def f0_check(path):
        return classify_f0(*recorded([checker, "--input", path, "--fuel", fuel], path.stem, "f0", (0, 1, 2, 3),
                                     cwd=checker.parent, env=isolated_env))

    def stage0_mf_check(name, manifest):
        return classify_stage0(*recorded([binary, "check", manifest], name, "stage0", (0, 1, 2)), multifile=True)

    def f0_mf_check(name, manifest):
        bundle_bytes = f0_build.assemble_build_bundle(manifest, mf_tool_fp)
        bundle_path = manifest.parent / ".diff-build-bundle.txt"
        out_path = manifest.parent / ".diff-driver-out.json"
        bundle_path.write_bytes(bundle_bytes)
        return classify_f0_multifile(
            *recorded(
                [mf_driver, "--input", bundle_path, "--output", out_path, "--fuel", multifile_fuel],
                name,
                "f0",
                (0, 1, 2, 3, 11, 14),
                cwd=mf_driver.parent,
                env=isolated_env,
            )
        )

    controls = []
    try:
        summary = run_verdicts(cases, stage0_check, f0_check, work_dir)
        mf_summary = run_multifile_verdicts(mf_cases, stage0_mf_check, f0_mf_check, work_dir)
        # The old gate counted this real runtime exit as a language rejection.
        # Keep actual negative controls beside the normal corpus on every run.
        control_source = work_dir / "corpus/u8_overflow_literal.cappu"
        for label, options, expected_kind in [
            ("fuel-control", ["--fuel", "1"], "execution_fuel_exhausted"),
            ("allocation-control", ["--heap-budget", "0"], "input_io_failure"),
        ]:
            result = recorded([checker, "--input", control_source, *options], control_source.stem,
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

        mf_control_bundle = work_dir / "multifile-corpus/mf_d053_omitted_as/.diff-build-bundle.txt"
        mf_control_out = work_dir / "multifile-corpus/mf_d053_omitted_as/.diff-control-out.json"
        mf_neg_bundle = work_dir / "multifile-corpus/mf_private_item_rejected/.diff-build-bundle.txt"
        mf_neg_out = work_dir / "multifile-corpus/mf_private_item_rejected/.diff-control-out.json"
        for label, case_key, bundle_in, out_file, options, expected_kind in [
            ("multifile-fuel-control", "mf_d053_omitted_as", mf_control_bundle, mf_control_out, ["--fuel", "1"], "execution_fuel_exhausted"),
            ("multifile-allocation-control", "mf_d053_omitted_as", mf_control_bundle, mf_control_out, ["--heap-budget", "0"], "input_io_failure"),
            ("multifile-analysis-allocation-control", "mf_private_item_rejected", mf_neg_bundle, mf_neg_out, ["--heap-budget", "27"], "allocation_failure"),
        ]:
            result = recorded(
                [mf_driver, "--input", bundle_in, "--output", out_file, *options],
                case_key,
                label,
                (0, 1, 2, 3, 11, 14),
                cwd=mf_driver.parent,
                env=isolated_env,
            )
            try:
                verdict = classify_f0_multifile(*result)
            except verify.Failure as error:
                if not error.incomplete or error.kind != expected_kind:
                    raise
                controls.append({"name": label, "status": "passed", "result": "incomplete",
                                 "kind": error.kind, "source_sha256": verify.digest(bundle_in)})
            else:
                raise DiffFailure("fault_control_failure", f"{label} became a static verdict: {verdict}")
    finally:
        (work_dir / "commands.json").write_text(json.dumps(observations, indent=2) + "\n", encoding="utf-8")
    corpus_digest = _digest_bytes("\n---\n".join(f"{name}\n{src}" for name, src in cases).encode("utf-8"))
    mf_corpus_digest = _digest_bytes(
        "\n===\n".join(
            f"{name}\n" + "\n---\n".join(f"{rel}\n{files[rel]}" for rel in sorted(files))
            for name, files in mf_cases
        ).encode("utf-8")
    )
    return {
        "status": "passed", "scope": "static-verdicts", "seed": seed, "fuel": fuel,
        "generated_count": count, "curated_count": len(CURATED_EDGE_CASES),
        "corpus_sha256": corpus_digest, "checker_sha256": verify_lexer.digest(checker),
        "c_sha256": verify_lexer.digest(c_source), "commands": observations,
        "fault_controls": controls, **summary,
        "multifile": {
            "generated_count": multifile_count,
            "curated_count": len(CURATED_MULTIFILE_CASES),
            "fuel": multifile_fuel,
            "corpus_sha256": mf_corpus_digest,
            "driver_sha256": mf_driver_sha,
            "c_sha256": verify_lexer.digest(mf_c_source),
            **mf_summary,
        },
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--multifile-count", type=int, default=DEFAULT_MULTIFILE_COUNT)
    parser.add_argument("--fuel", type=int, default=DEFAULT_FUEL)
    parser.add_argument("--multifile-fuel", type=int, default=DEFAULT_MULTIFILE_FUEL)
    parser.add_argument("--cappu", type=Path, help="existing stage 0 binary; otherwise build release")
    parser.add_argument("--output", type=Path, help="new retained evidence directory")
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args(argv)
    if args.count < 0 or args.multifile_count < 0 or args.fuel <= 0 or args.multifile_fuel <= 0 or args.timeout <= 0:
        parser.error("counts must be nonnegative; fuel budgets and timeout must be positive")
    def run(ctx):
        binary = args.cappu
        if binary is None:
            ctx.recorder.run(["cargo", "build", "--release", "--offline", "--bin", "cappu"])
            binary = ROOT / "build/stage0/release" / ("cappu.exe" if os.name == "nt" else "cappu")
        ctx.report["f0_diff"] = accept(
            ctx.recorder,
            binary.resolve(),
            ctx.cc,
            seed=args.seed,
            count=args.count,
            multifile_count=args.multifile_count,
            fuel=args.fuel,
            multifile_fuel=args.multifile_fuel,
        )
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

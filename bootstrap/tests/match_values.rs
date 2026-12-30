//! v0.4.30 (§2.6.1) value-producing `match` in Stage 0: the whole
//! initializer of `let`, the whole value of `return` or an assignment, an
//! expression statement, the value tail of a match arm, and an operand of a
//! call, builtin operation, operator, constructor or condition, including
//! the right operand of `&&` / `||` and a loop condition, together with the
//! operand boundary and the cleanup of earlier operands and partial
//! constructions on an arm return. Every runnable case runs the interpreter
//! and the actual C11 binary against hand-written events. The remaining
//! positions stay unsupported (E0002).
mod common;

use cappu_bootstrap::{
    compile, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp, Value},
    Category, CheckedProgram, IntTy,
};
use std::{collections::BTreeMap, process::Command};

const NOTE: &str = "
extern fn observe(tag:usize);
class Note { tag:usize, drop(&mut self) {observe(self.tag);} }
fn note(tag:usize)->Note {return Note{tag:tag};}
fn pick(tag:usize)->Option<Note> { if tag == 0 { return None; } return Some(note(tag)); }
fn discard<T:allow drop>(value:T) {}
";

const TICKET: &str = "
linear concept Live {}
class Ticket {}
extern fn issue() -> Ticket +Live;
extern fn release(t: Ticket ~Live);
";

const SHAPE: &str = "
type Pair = { left: u32, right: u32 };
type Payload = union { number: u32, pair: Pair };
class Shape {
    priv tag: u8,
    priv payload: Payload,
    invariant((self.tag == 0 && active(self.payload.number))
        || (self.tag == 1 && active(self.payload.pair)))
    pub match { Number: number, Both: pair }
}
fn number(n: u32) -> Shape { return Shape { tag: 0, payload: Payload { number: n } }; }
fn both(a: u32, b: u32) -> Shape {
    return Shape { tag: 1, payload: Payload { pair: Pair { left: a, right: b } } };
}
";

fn config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("observe".into(), HostOp::Observe),
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}

fn native(program: &CheckedProgram, source: &str) -> std::process::Output {
    let used = config()
        .bindings
        .into_iter()
        .filter(|(name, _)| source.contains(&format!("extern fn {name}(")))
        .collect();
    let output =
        common::directory("match values").join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let artifact = program
        .build_native(
            "values.cappu",
            &output,
            &BuildConfig {
                bindings: used,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    Command::new(artifact.executable).output().unwrap()
}

fn events(output: &std::process::Output) -> Vec<usize> {
    String::from_utf8_lossy(&output.stderr)
        .lines()
        .filter_map(|line| {
            line.strip_prefix("observe[")?
                .strip_suffix(']')?
                .parse()
                .ok()
        })
        .collect()
}

fn bindings(source: &str) -> Config {
    let mut config = config();
    config
        .bindings
        .retain(|name, _| source.contains(&format!("extern fn {name}(")));
    config
}

/// Both executions return `value` after exactly `expected` observations.
fn run(source: &str, value: Value, expected: &[usize]) {
    let program = compile(source).unwrap_or_else(|e| panic!("{source}\n{e:?}"));
    let native = native(&program, source);
    let mut actual = Vec::new();
    let result = program
        .run_with_observations("main", bindings(source), &mut actual)
        .unwrap();
    assert_eq!(result.value, value, "{source}");
    assert_eq!(actual, expected, "{source}");
    assert!(
        native.status.success(),
        "{}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(
        String::from_utf8_lossy(&native.stdout).trim(),
        result.to_json()
    );
    assert_eq!(events(&native), expected, "{source}");
}

/// Both executions stop with `code` after exactly `expected` observations.
fn trap(source: &str, code: &str, expected: &[usize]) {
    let program = compile(source).unwrap_or_else(|e| panic!("{source}\n{e:?}"));
    let native = native(&program, source);
    let mut actual = Vec::new();
    let error = program
        .run_with_observations("main", bindings(source), &mut actual)
        .unwrap_err();
    assert_eq!(error.code, code, "{error:?}");
    assert_eq!(actual, expected);
    assert_eq!(native.status.code(), Some(3));
    assert!(native.stdout.is_empty());
    let diagnostic = format!(":{}:{}: error[{code}]:", error.span.line, error.span.column);
    let stderr = String::from_utf8_lossy(&native.stderr);
    assert!(stderr.contains(&diagnostic), "{stderr}");
    assert_eq!(events(&native), expected);
}

fn rejects(source: &str, code: &str) -> cappu_bootstrap::Diagnostic {
    let Err(error) = compile(source) else {
        panic!("accepted {source}")
    };
    assert_eq!(error.code, code, "{source}\n{error:?}");
    error
}

#[test]
fn context_reaches_every_arm_value() {
    // ME01: the u8 annotation types both literals and the addition.
    run(
        "fn value(o: Option<u8>) -> u8 {
            let x: u8 = match o { Some(_) => 1 + 2, None => 4 };
            return x;
        }
        fn main() -> u8 { return value(Some(9u8)) * 10 + value(None); }",
        Value::Integer(34, IntTy::U8),
        &[],
    );
    // The arm value is computed in u8, so it traps instead of widening.
    trap(
        "fn main() -> u8 {
            let o: Option<u8> = Some(1u8);
            let x: u8 = match o { Some(_) => 250 + 10, None => 4 };
            return x;
        }",
        "E4010",
        &[],
    );
    // Without context an unsuffixed literal is i32 (§4.1).
    run(
        "fn main() -> i32 {
            let o: Option<u8> = None;
            let x = match o { Some(_) => 1, None => 2 };
            return x;
        }",
        Value::Integer(2, IntTy::I32),
        &[],
    );
}

#[test]
fn return_arms_and_returned_matches() {
    // ME05: the None arm returns from the function, not from the match.
    run(
        "fn add_one(o: Option<u8>) -> u8 {
            let value: u8 = match o { Some(n) => { let copy = n; copy }, None => { return 7; } };
            return value + 1;
        }
        fn main() -> u8 { return add_one(Some(4u8)) * 10 + add_one(None); }",
        Value::Integer(57, IntTy::U8),
        &[],
    );
    // `return match` takes the function result as context.
    run(
        "fn choose(o: Option<u8>) -> u8 { return match o { Some(n) => n, None => 9 }; }
        fn main() -> u8 { return choose(Some(3u8)) * 10 + choose(None); }",
        Value::Integer(39, IntTy::U8),
        &[],
    );
    // ME06: no arm completes normally. Context still types the result.
    run(
        "fn f(o: Option<u8>) -> u8 {
            let x: u8 = match o { Some(_) => { return 1; }, None => { return 2; } };
            return x;
        }
        fn g(o: Option<u8>) -> u8 {
            return match o { Some(_) => { return 3; }, None => { return 4; } };
        }
        fn main() -> u8 { return f(Some(0u8)) * 10 + f(None) + g(Some(0u8)) * 10 + g(None); }",
        Value::Integer(10 + 2 + 30 + 4, IntTy::U8),
        &[],
    );
    // A named result without any type needs an annotation.
    rejects(
        "fn f(o: Option<u8>) -> u8 {
            let x = match o { Some(_) => { return 1; }, None => { return 2; } };
            return x;
        }",
        "E2003",
    );
}

#[test]
fn arm_blocks_tails_and_nested_matches() {
    // ME07: a block tail, a direct expression, a nested tail match in a
    // block, and a nested match as the direct arm expression.
    let source = "
        fn nested(a: Option<u8>, b: Option<u8>) -> u8 {
            let x: u8 = match a { Some(_) => { match b { Some(m) => m, None => 5 } }, None => 6 };
            return x;
        }
        fn direct(a: Option<u8>, b: Option<u8>) -> u8 {
            return match a { Some(_) => match b { Some(m) => { m }, None => 5 }, None => 6, };
        }
        fn main() -> u32 {
            return nested(Some(1u8), Some(3u8)) as u32 * 100000
                + nested(Some(1u8), None) as u32 * 10000
                + nested(None, Some(3u8)) as u32 * 1000
                + direct(Some(1u8), Some(3u8)) as u32 * 100
                + direct(Some(1u8), None) as u32 * 10
                + direct(None, None) as u32;
        }";
    run(source, Value::Integer(356356, IntTy::U32), &[]);
    // `{ v; }`, `{}` and a discarded nested match all produce void.
    for arm in [
        "Some(v) => { v; }",
        "Some(_) => {}",
        "Some(_) => { match o { Some(m) => m, None => 1u8 }; }",
    ] {
        rejects(
            &format!(
                "fn main() -> u8 {{
                    let o: Option<u8> = Some(1u8);
                    let x: u8 = match o {{ {arm}, None => 4 }};
                    return x;
                }}"
            ),
            "E2001",
        );
    }
}

#[test]
fn result_is_reserved_before_arm_locals_are_cleaned() {
    // ME11: the arm value is reserved, then `local` is destroyed; the
    // result reaches `x` without being destroyed or transferred twice.
    run(
        &format!(
            "{NOTE}
            fn main() -> usize {{
                let x: Note = match pick(1) {{
                    Some(n) => {{ observe(2); let local = note(3); discard(n); note(4) }},
                    None => note(5),
                }};
                observe(6);
                return x.tag;
            }}"
        ),
        Value::Integer(4, IntTy::Usize),
        &[2, 1, 3, 6, 4],
    );
    // ME10: the operand remainder (`guard`) is cleaned before the arm body.
    run(
        &format!(
            "{NOTE}
            class Wrap {{ guard: Note, inner: Option<Note> }}
            fn wrap(tag: usize) -> Wrap {{ return Wrap {{ guard: note(10), inner: pick(tag) }}; }}
            fn main() -> usize {{
                let x = match wrap(1).inner {{ Some(n) => {{ observe(2); n }}, None => note(5) }};
                observe(6);
                return x.tag;
            }}"
        ),
        Value::Integer(1, IntTy::Usize),
        &[10, 2, 6, 1],
    );
    // Results declared inside a loop body are initialized afresh each round.
    run(
        &format!(
            "{NOTE}
            fn main() -> usize {{
                let mut i: usize = 0;
                let mut total: usize = 0;
                while i < 3 {{
                    let n = match pick(i) {{ Some(n) => n, None => note(7) }};
                    total = total + n.tag;
                    i = i + 1;
                }}
                return total;
            }}"
        ),
        Value::Integer(10, IntTy::Usize),
        &[7, 1, 2],
    );
}

#[test]
fn tail_temporaries_end_with_the_tail_expression() {
    // The arm value is its own full expression: the `note(2)` temporary is
    // cleaned when it ends, then the arm local `a` at the arm exit.
    run(
        &format!(
            "{NOTE}
            fn main() -> usize {{
                let o: Option<u8> = Some(1u8);
                let x: usize = match o {{ Some(_) => {{ let a = note(1); note(2).tag }}, None => 0 }};
                observe(9);
                return x;
            }}"
        ),
        Value::Integer(2, IntTy::Usize),
        &[2, 1, 9],
    );
    // `let _` discards at once; `let mut` storage stays assignable.
    run(
        &format!(
            "{NOTE}
            fn main() -> u8 {{
                let o: Option<u8> = Some(1u8);
                let _ = match o {{ Some(_) => note(1), None => note(2) }};
                observe(3);
                let mut y = match o {{ Some(n) => n, None => 0u8 }};
                y = y + 1;
                return y;
            }}"
        ),
        Value::Integer(2, IntTy::U8),
        &[1, 3],
    );
}

#[test]
fn generic_and_borrowed_operands() {
    run(
        "fn or_else<T: allow drop>(o: Option<T>, d: T) -> T {
            let x = match o { Some(v) => v, None => d };
            return x;
        }
        fn main() -> u32 { return or_else(Some(3u32), 4u32) * 10 + or_else(None, 5u32); }",
        Value::Integer(35, IntTy::U32),
        &[],
    );
    run(
        &format!(
            "{SHAPE}
            fn sum(shape: &Shape) -> u32 {{
                return match &*shape {{ Number(n) => *n, Both(p) => p.left + p.right }};
            }}
            fn main() -> u32 {{ let s = both(2, 5); return sum(&s); }}"
        ),
        Value::Integer(7, IntTy::U32),
        &[],
    );
}

#[test]
fn cleanup_trap_after_the_result_is_reserved() {
    // ME19: the Bomb local traps after the arm value is reserved. Nothing
    // cleans the reserved Note or continues past the arm.
    trap(
        &format!(
            "{NOTE}
            class Bomb{{field:usize,drop(&mut self){{observe(9);let zero:i32=0;1/zero;}}}}
            fn main() -> usize {{
                let x: Note = match pick(1) {{ Some(n) => {{ let bomb = Bomb{{field:1}}; n }}, None => note(5) }};
                observe(6);
                return x.tag;
            }}"
        ),
        "E4010",
        &[9],
    );
}

#[test]
fn discarded_results_follow_ordinary_drop_rules() {
    // ME12: an affine result is destroyed when its statement ends.
    run(
        &format!(
            "{NOTE}
            fn main() {{
                match pick(1) {{ Some(n) => {{ observe(2); n }}, None => note(9) }};
                observe(3);
            }}"
        ),
        Value::Unit,
        &[2, 1, 3],
    );
    // A void arm value is an ordinary void result.
    run(
        &format!(
            "{NOTE}
            fn main() {{
                let o: Option<u8> = Some(1u8);
                match o {{ Some(_) => observe(1), None => {{}} }};
                observe(2);
            }}"
        ),
        Value::Unit,
        &[1, 2],
    );
    // A result with a live obligation cannot be discarded.
    rejects(
        &format!(
            "{TICKET}
            fn main() {{
                let o: Option<u8> = Some(1u8);
                match o {{ Some(_) => issue(), None => issue() }};
            }}"
        ),
        "E3002",
    );
}

#[test]
fn linear_results_check_every_normal_arm() {
    // ME16: each normal edge is checked on its own; the other arm's result
    // does not offset the ticket left in `extra`.
    rejects(
        &format!(
            "{TICKET}
            fn main() {{
                let o: Option<u8> = Some(1u8);
                let t = match o {{ Some(_) => {{ let extra = issue(); issue() }}, None => issue() }};
                release(t);
            }}"
        ),
        "E3002",
    );
    let source = format!(
        "{TICKET}
        fn main() {{
            let o: Option<u8> = Some(1u8);
            let t = match o {{ Some(_) => {{ let extra = issue(); release(extra); issue() }}, None => issue() }};
            release(t);
        }}"
    );
    let program = compile(&source).unwrap();
    let expected = program.run("main", bindings(&source)).unwrap();
    assert_eq!(expected.value, Value::Unit);
    let native = native(&program, &source);
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8_lossy(&native.stdout).trim(),
        expected.to_json()
    );
}

#[test]
fn arms_must_agree_without_relying_on_arm_order() {
    // ME03: normal arm values share one type; void does not merge with an
    // integer, and distinct integer types are not widened.
    for (arms, code) in [
        ("Some(_) => true, None => 1", "E2001"),
        ("Some(_) => {}, None => 1", "E2001"),
        ("None => 1, Some(_) => {}", "E2001"),
        ("Some(n) => n, None => 1u32", "E2001"),
        ("None => 1u32, Some(n) => n", "E2001"),
        // Without a typed arm, the defaults themselves must agree.
        ("Some(_) => 1, None => Some(1)", "E2001"),
        // None alone constrains nothing.
        ("Some(_) => None, None => None", "E2003"),
        ("Some(n) => n, None => 300", "E2006"),
    ] {
        rejects(
            &format!(
                "fn main() {{
                    let o: Option<u8> = Some(1u8);
                    let x = match o {{ {arms} }};
                }}"
            ),
            code,
        );
    }
    rejects(
        "fn main() { let o: Option<u8> = None; let x: i32 = match o { Some(_) => true, None => 1 }; }",
        "E2001",
    );
    // An annotation gives both arms their context.
    run(
        "fn main() -> u8 {
            let o: Option<u8> = Some(5u8);
            let x: u8 = match o { None => 1, Some(n) => n };
            let y: Option<u8> = match o { Some(_) => None, None => Some(1u8) };
            match y { Some(_) => { return 0; }, None => { return x; } };
        }",
        Value::Integer(5, IntTy::U8),
        &[],
    );
}

#[test]
fn unannotated_results_combine_arm_constraints() {
    // §2.6.1: without context the arms together fix the result type. A
    // literal or None takes the type of a typed arm, in either arm order.
    for arms in ["Some(n) => n, None => 1", "None => 1, Some(n) => n"] {
        let source = format!(
            "fn value(o: Option<u8>) -> u8 {{ let x = match o {{ {arms} }}; return x; }}
            fn main() -> u8 {{ return value(Some(7u8)) * 10 + value(None); }}"
        );
        run(&source, Value::Integer(71, IntTy::U8), &[]);
        // The literal arm computes in u8, so it traps instead of widening.
        let source = source.replace("None => 1", "None => 250 + 10");
        trap(&source, "E4010", &[]);
    }
    for arms in [
        "Some(n) => Some(n), None => None",
        "None => None, Some(n) => Some(n)",
    ] {
        run(
            &format!(
                "fn main() -> u8 {{
                    let o: Option<u8> = Some(4u8);
                    let x = match o {{ {arms} }};
                    match x {{ Some(n) => {{ return n; }}, None => {{ return 0; }} }};
                }}"
            ),
            Value::Integer(4, IntTy::U8),
            &[],
        );
    }
    // A generic call fixed only by an unsuffixed literal takes the type of
    // the other arm as well (§2.7); explicit type arguments do not.
    for arms in ["Some(n) => n, None => id(1)", "None => id(1), Some(n) => n"] {
        let source = format!(
            "fn id<T: Copy>(x: T) -> T {{ return x; }}
            fn value(o: Option<u8>) -> u8 {{ let x = match o {{ {arms} }}; return x; }}
            fn main() -> u8 {{ return value(Some(7u8)) * 10 + value(None); }}"
        );
        run(&source, Value::Integer(71, IntTy::U8), &[]);
        rejects(&source.replace("id(1)", "id::<i32>(1)"), "E2001");
    }
    // Without another constraint the call keeps its default i32.
    run(
        "fn id<T: Copy>(x: T) -> T { return x; }
        fn main() -> i32 {
            let o: Option<u8> = None;
            let x = match o { Some(_) => id(1), None => id(-2) };
            return x;
        }",
        Value::Integer(-2, IntTy::I32),
        &[],
    );
    // A discarded result without any typed arm needs a type as well.
    rejects(
        "fn main() { let o: Option<u8> = None; match o { Some(_) => None, None => None }; }",
        "E2003",
    );
    // Only defaults: the integer default is i32 (§4.1), also inside Some.
    run(
        "fn main() -> i32 {
            let o: Option<u8> = Some(3u8);
            let x = match o { Some(_) => Some(1), None => None };
            match x { Some(n) => { return n; }, None => { return 0; } };
        }",
        Value::Integer(1, IntTy::I32),
        &[],
    );
    run(
        "fn main() -> i32 {
            let o: Option<u8> = None;
            let x = match o { Some(_) => 1, None => -2 };
            return x;
        }",
        Value::Integer(-2, IntTy::I32),
        &[],
    );
    // A finite tagged class, both arm orders, with a literal or generic call.
    for arms in [
        "A(n) => n, B(_) => 1",
        "B(_) => 1, A(n) => n",
        "A(n) => n, B(_) => id(1)",
        "B(_) => id(1), A(n) => n",
    ] {
        run(
            &format!(
                "fn id<T: Copy>(x: T) -> T {{ return x; }}
                type U = union {{ a: u8, b: bool }};
                class V {{
                    priv tag: u8,
                    priv payload: U,
                    invariant((self.tag == 0 && active(self.payload.a))
                        || (self.tag == 1 && active(self.payload.b)))
                    pub match {{ A: a, B: b }}
                }}
                fn f(v: V) -> u8 {{ let x = match v {{ {arms} }}; return x; }}
                fn main() -> u8 {{
                    return f(V {{ tag: 0, payload: U {{ a: 2 }} }}) * 10
                        + f(V {{ tag: 1, payload: U {{ b: true }} }});
                }}"
            ),
            Value::Integer(21, IntTy::U8),
            &[],
        );
    }
    // A nested tail match shares the result; an inner result gives its type
    // to the outer arm that reads it.
    run(
        "fn f(o: Option<u8>, p: Option<u8>) -> u8 {
            let x = match o { Some(_) => match p { Some(m) => m, None => 1 }, None => 2 };
            let y = match p { None => 3, Some(_) => { let k = match o { None => 4, Some(n) => n }; k } };
            return x + y;
        }
        fn main() -> u8 { return f(Some(5u8), Some(7u8)) * 10 + f(None, None); }",
        Value::Integer(125, IntTy::U8),
        &[],
    );
}

#[test]
fn tagged_class_operands_produce_values() {
    run(
        &format!(
            "{SHAPE}
            fn total(shape: Shape) -> u32 {{
                let value: u32 = match shape {{ Number(n) => n, Both(p) => p.left + p.right }};
                return value;
            }}
            fn main() -> u32 {{ return total(number(5)) * 10 + total(both(2, 3)); }}"
        ),
        Value::Integer(55, IntTy::U32),
        &[],
    );
}

#[test]
fn assignment_targets_give_context() {
    // ME02 (assignment): the target's storage type types every arm value.
    run(
        "fn update(o: Option<u8>) -> u8 {
            let mut x: u8 = 1;
            x = match o { Some(n) => n, None => x + 1 };
            return x;
        }
        fn main() -> u8 { return update(Some(5u8)) * 10 + update(None); }",
        Value::Integer(52, IntTy::U8),
        &[],
    );
    trap(
        "fn main() -> u8 {
            let o: Option<u8> = Some(1u8);
            let mut x: u8 = 0;
            x = match o { Some(_) => 250 + 10, None => 1 };
            return x;
        }",
        "E4010",
        &[],
    );
    // The right side finishes first: the result is reserved and the arm
    // local cleaned, then the old value of `x` is replaced.
    run(
        &format!(
            "{NOTE}
            fn main() -> usize {{
                let mut x = note(1);
                x = match pick(2) {{ Some(n) => {{ let local = note(3); n }}, None => note(4) }};
                observe(5);
                return x.tag;
            }}"
        ),
        Value::Integer(2, IntTy::Usize),
        &[3, 1, 5, 2],
    );
    // An arm that moves the target out leaves nothing to replace.
    run(
        &format!(
            "{NOTE}
            fn main() -> usize {{
                let mut x = note(1);
                let o: Option<u8> = Some(0u8);
                x = match o {{ Some(_) => x, None => note(4) }};
                observe(5);
                return x.tag;
            }}"
        ),
        Value::Integer(1, IntTy::Usize),
        &[5, 1],
    );
    // Field and reference targets.
    run(
        &format!(
            "{NOTE}
            class Pair {{ a: Note, b: usize }}
            fn main() -> usize {{
                let o: Option<u8> = None;
                let mut p = Pair {{ a: note(1), b: 0 }};
                p.b = match o {{ Some(_) => 3, None => 7 }};
                p.a = match pick(2) {{ Some(n) => n, None => note(4) }};
                observe(5);
                return p.a.tag + p.b;
            }}"
        ),
        Value::Integer(9, IntTy::Usize),
        &[1, 5, 2],
    );
    run(
        "fn set(r: &mut u8, o: Option<u8>) { *r = match o { Some(n) => n, None => 9 }; }
        fn main() -> u8 {
            let mut v: u8 = 0;
            set(&mut v, None);
            let a = v;
            set(&mut v, Some(4u8));
            return a * 10 + v;
        }",
        Value::Integer(94, IntTy::U8),
        &[],
    );
    run(
        "type U = union { x: i32, y: u8 };
        fn main() -> u8 {
            let o: Option<u8> = Some(3u8);
            let mut u = U { x: 1 };
            u.y = match o { Some(n) => n, None => 9 };
            return u.y;
        }",
        Value::Integer(3, IntTy::U8),
        &[],
    );
    rejects(
        "fn main() { let o: Option<u8> = None; let x: u8 = 0; x = match o { Some(n) => n, None => 1 }; }",
        "E2007",
    );
}

#[test]
fn assigned_match_values_may_rebuild_a_moved_host() {
    // §2.3.1 evaluates the value first (#374). Resolving the target's type
    // must not require the local; the store requires every host.
    let source = |body: &str| {
        format!(
            "{NOTE}
            type Pair = {{ a: Note, b: usize }};
            fn pair(tag: usize) -> Pair {{ return Pair {{ a: note(tag), b: 0 }}; }}
            fn f(o: Option<usize>) -> usize {{
                let mut p = pair(1);
                {{ let gone = p; }}
                {body}
            }}
            fn main() -> usize {{ return f(Some(3usize)) * 10 + f(None); }}"
        )
    };
    run(
        &source(
            "p.b = match o { Some(n) => { p = pair(2); n }, None => { p = pair(4); 5 } };
            return p.b;",
        ),
        Value::Integer(35, IntTy::Usize),
        &[1, 2, 1, 4],
    );
    // The rebuilt host's old field is cleaned after the value is reserved.
    run(
        &source(
            "p.a = match o { Some(n) => { p = pair(2); note(n) }, None => { return 9; } };
            return p.a.tag;",
        ),
        Value::Integer(39, IntTy::Usize),
        &[1, 2, 3, 1],
    );
    for body in [
        "p.b = match o { Some(n) => { p = pair(2); n }, None => 5 }; return 0;",
        "p.b = match o { Some(n) => n, None => 5 }; return 0;",
        "p.a = match o { Some(n) => note(n), None => note(5) }; return 0;",
        "p.b = match o { Some(n) => { p = pair(2); let q = p; n }, None => { p = pair(4); 5 } }; return 0;",
    ] {
        rejects(&source(body), "E3001");
    }
}

#[test]
fn coq_projection_reports_value_matches_out_of_scope() {
    let text = "linear concept Live {} class A {}
        extern fn acquire() -> Option<A +Live>;
        extern fn release(value: A ~Live);
        fn main() {
            let kept: Option<A +Live> = match acquire() { Some(value) => Some(value), None => None };
            match kept { Some(value) => { release(value); }, None => {} };
        }";
    assert!(compile(text).is_ok());
    let bindings = BTreeMap::from([
        ("acquire".into(), HostOp::Issue),
        ("release".into(), HostOp::Consume),
    ]);
    let error = emit_coq(text, &bindings).unwrap_err();
    assert_eq!(error.category, Category::Unsupported);
    assert!(error.message.contains("value-producing match"), "{error:?}");
}

#[test]
fn operands_take_context_and_keep_order() {
    // ME02: the parameter type reaches the arms, so this traps in u8.
    trap(
        "fn add(a: u8, b: u8) -> u8 { return a + b; }
        fn main() -> u8 {
            let o: Option<u8> = Some(3u8);
            return add(1, match o { Some(_) => 250 + 10, None => 0 });
        }",
        "E4010",
        &[],
    );
    // Binary operands, a match continued by an operator (ME30) and a
    // projected Copy result (ME32).
    run(
        "type Pair = { left: u8, right: u8 };
        fn main() -> u8 {
            let o: Option<u8> = Some(3u8);
            let x: u8 = match o { Some(n) => n, None => 1 } * 2;
            let y = match o { Some(n) => Pair { left: n, right: 1 }, None => Pair { left: 0, right: 0 } }.left;
            return 10 + match o { Some(n) => n, None => 1 } + x + y;
        }",
        Value::Integer(22, IntTy::U8),
        &[],
    );
    // ME20 / ME09: the earlier argument is created first, the arm runs once,
    // then the later argument; the callee receives all three.
    run(
        &format!(
            "{NOTE}
            fn take(a: Note, b: usize, c: Note) -> usize {{ observe(b); return a.tag + c.tag; }}
            fn main() -> usize {{
                let o: Option<usize> = Some(5);
                return take(note(1), match o {{ Some(n) => {{ observe(n); n }}, None => 0 }}, note(2));
            }}"
        ),
        Value::Integer(3, IntTy::Usize),
        &[5, 5, 2, 1],
    );
    // An earlier argument is evaluated before the arm: a copied local keeps
    // its old value, and a borrowed one stays borrowed through the arm.
    run(
        "fn add(a: u8, n: u8) -> u8 { return a + n; }
        fn bump(r: &mut u8, n: u8) -> u8 { *r = *r + n; return *r; }
        fn main() -> u8 {
            let mut x: u8 = 1;
            let o: Option<u8> = Some(2u8);
            let y = add(x, match o { Some(n) => { x = 5; n }, None => 0 });
            let z = bump(&mut x, match o { Some(n) => n, None => 0 });
            return y * 10 + z;
        }",
        Value::Integer(37, IntTy::U8),
        &[],
    );
    rejects(
        "fn bump(r: &mut u8, n: u8) -> u8 { *r = *r + n; return *r; }
        fn main() -> u8 {
            let mut x: u8 = 1;
            let o: Option<u8> = Some(2u8);
            return bump(&mut x, match o { Some(n) => x + n, None => 0 });
        }",
        "E3006",
    );
    // A statement starting with a match continues as one expression; it is
    // never split at the closing brace (ME30).
    run(
        &format!(
            "{NOTE}
            fn main() -> usize {{
                let o: Option<usize> = None;
                match o {{ Some(n) => n, None => {{ observe(7); 3usize }} }} + 1;
                return match o {{ Some(n) => n, None => 4 }} * 2;
            }}"
        ),
        Value::Integer(8, IntTy::Usize),
        &[7],
    );
}

#[test]
fn operand_results_combine_with_their_context() {
    // §2.6.1 / §2.7: without context an operand match takes the type of its
    // typed arms, and that type reaches the operands around it, as a typed
    // operand's would. Literal and defaulted arms still take the context.
    let cases = [
        ("return 1 + match o { Some(m) => m, None => 0 };", 5),
        ("if 4 == match o { Some(m) => m, None => 0 } { return 1u8; } return 0u8;", 1),
        ("return id(match o { Some(m) => m, None => 0 });", 4),
        (
            "let x = match o { Some(_) => match o { Some(m) => m, None => 0 } + 1, None => 2 }; return x;",
            5,
        ),
        (
            "return 1 + match o { Some(_) => 2 + match o { Some(m) => m, None => 0 }, None => 0 };",
            7,
        ),
        ("return match o { Some(_) => 1, None => 2 } + 3u8;", 4),
        // Without any typed arm the defaults apply: i32.
        (
            "let y = id(match o { Some(_) => 1, None => 0 }); let z: i32 = y; return z as u8;",
            1,
        ),
    ];
    for (body, value) in cases {
        run(
            &format!(
                "fn id<T: Copy>(x: T) -> T {{ return x; }}
                fn main() -> u8 {{ let o: Option<u8> = Some(4u8); {body} }}"
            ),
            Value::Integer(value, IntTy::U8),
            &[],
        );
    }
    // No implicit widening between the context and the arms.
    for body in [
        "let y: i32 = 1 + match o { Some(m) => m, None => 0 };",
        "let y = 1u32 + match o { Some(m) => m, None => 0 };",
        "let y = 1 + match o { Some(m) => m, None => 0u32 };",
    ] {
        rejects(
            &format!("fn main() {{ let o: Option<u8> = Some(4u8); {body} }}"),
            "E2001",
        );
    }
    // The other operands compute in the inferred u8.
    trap(
        "fn main() -> u8 {
            let o: Option<u8> = Some(4u8);
            return match o { Some(m) => m, None => 0 } + 250 + 10;
        }",
        "E4010",
        &[],
    );
}

#[test]
fn arm_returns_clean_earlier_operands() {
    // ME23: the arm local first, then the earlier argument, then the
    // function local. On the normal path the callee consumes the argument.
    let source = format!(
        "{NOTE}
        fn take(a: Note, b: u8) -> u8 {{ observe(a.tag); return b; }}
        fn f(o: Option<u8>) -> u8 {{
            let early = note(1);
            return take(note(2), match o {{ Some(n) => {{ let inner = note(3); n }}, None => {{ let inner = note(4); return 9; }} }});
        }}"
    );
    run(
        &format!("{source} fn main() -> u8 {{ return f(None); }}"),
        Value::Integer(9, IntTy::U8),
        &[4, 2, 1],
    );
    run(
        &format!("{source} fn main() -> u8 {{ return f(Some(5u8)); }}"),
        Value::Integer(5, IntTy::U8),
        &[3, 2, 2, 1],
    );
    // ME26: inner arm local, inner call operand, outer arm local, outer call
    // operand, then the function local.
    run(
        &format!(
            "{NOTE}
            fn take(a: Note, b: u8) -> u8 {{ return b; }}
            fn f(o: Option<u8>) -> u8 {{
                let early = note(1);
                return take(note(2), match o {{
                    Some(n) => {{ let outer = note(3); take(note(4), match o {{ Some(m) => {{ let inner = note(5); return m; }}, None => 0 }}) }},
                    None => 0,
                }});
            }}
            fn main() -> u8 {{ return f(Some(6u8)); }}"
        ),
        Value::Integer(6, IntTy::U8),
        &[5, 4, 3, 2, 1],
    );
    // ME24: fields initialize in source order; a return in `b` cleans the
    // earlier `a`, then `c`, and never runs the Record destructor.
    run(
        &format!(
            "{NOTE}
            class Record {{ a: Note, b: Note, c: Note, drop(&mut self) {{ observe(9); }} }}
            fn f(o: Option<usize>) -> usize {{
                let r = Record {{ c: note(3), a: note(1), b: match o {{ Some(n) => note(n), None => {{ return 0; }} }} }};
                return 7;
            }}
            fn main() -> usize {{ return f(None); }}"
        ),
        Value::Integer(0, IntTy::Usize),
        &[1, 3],
    );
    // ME24 contrasts. A completed Record runs its destructor and then cleans
    // its fields in declaration order reversed, not in initialization order.
    // An unfinished sub-construction cleans its own initialized field first,
    // before the outer fields, and neither destructor runs. A construction
    // that is itself a later argument leaves its frame before the earlier
    // argument of the enclosing call.
    let record = format!(
        "{NOTE}
        class Record {{ a: Note, b: Note, c: Note, drop(&mut self) {{ observe(9); }} }}
        class Inner {{ p: Note, q: Note, drop(&mut self) {{ observe(98); }} }}
        class Outer {{ a: Note, b: Inner, c: Note, drop(&mut self) {{ observe(97); }} }}
        fn take(a: Note, r: Record) -> usize {{ return 0; }}"
    );
    run(
        &format!(
            "{record}
            fn f(o: Option<usize>) -> usize {{
                let r = Record {{ c: note(3), a: note(1), b: match o {{ Some(n) => note(n), None => {{ return 0; }} }} }};
                return 7;
            }}
            fn main() -> usize {{ return f(Some(2)); }}"
        ),
        Value::Integer(7, IntTy::Usize),
        &[9, 3, 2, 1],
    );
    run(
        &format!(
            "{record}
            fn f(o: Option<usize>) -> usize {{
                let early = note(6);
                let r = Outer {{ c: note(3), a: note(1), b: Inner {{ q: note(5), p: match o {{
                    Some(n) => note(n),
                    None => {{ let inner = note(4); return 7; }},
                }} }} }};
                return 0;
            }}
            fn main() -> usize {{ return f(None); }}"
        ),
        Value::Integer(7, IntTy::Usize),
        &[4, 5, 1, 3, 6],
    );
    run(
        &format!(
            "{record}
            fn f(o: Option<usize>) -> usize {{
                let early = note(6);
                return take(note(2), Record {{ c: note(3), a: note(1), b: match o {{
                    Some(n) => note(n),
                    None => {{ let inner = note(4); return 7; }},
                }} }});
            }}
            fn main() -> usize {{ return f(None); }}"
        ),
        Value::Integer(7, IntTy::Usize),
        &[4, 1, 3, 2, 6],
    );
    // An arm local traps on the return edge: the reserved function result is
    // never delivered and the earlier argument is never cleaned.
    trap(
        &format!(
            "{NOTE}
            class Bomb{{field:usize,drop(&mut self){{observe(8);let zero:i32=0;1/zero;}}}}
            fn take(a: Note, c: u8) -> u8 {{ return c; }}
            fn f(o: Option<u8>) -> u8 {{
                let early = note(1);
                return take(note(2), match o {{ Some(n) => n, None => {{ let inner = Bomb{{field:0}}; return 9; }} }});
            }}
            fn main() -> u8 {{ let x = f(None); observe(6); return x; }}"
        ),
        "E4010",
        &[8],
    );
    // ME34: a destructor traps while the return cleans the earlier operand;
    // the cleanup stops there and the function result is never delivered.
    trap(
        &format!(
            "{NOTE}
            class Bomb{{field:usize,drop(&mut self){{observe(8);let zero:i32=0;1/zero;}}}}
            fn take(a: Note, b: Bomb, c: u8) -> u8 {{ return c; }}
            fn f(o: Option<u8>) -> u8 {{
                let early = note(1);
                return take(note(2), Bomb{{field:0}}, match o {{ Some(n) => n, None => {{ let inner = note(4); return 9; }} }});
            }}
            fn main() -> u8 {{ let x = f(None); observe(6); return x; }}"
        ),
        "E4010",
        &[4, 8],
    );
}

#[test]
fn operand_boundaries_clean_before_the_arm() {
    // `T` keeps a Note beside its payload, so the discriminant remainder is
    // observable apart from the wrapper's `guard`.
    let shapes = format!(
        "{NOTE}
        class Bomb{{field:usize,drop(&mut self){{observe(8);let zero:i32=0;1/zero;}}}}
        type U = union {{ a: usize, b: usize }};
        class T {{
            priv tag: u8,
            priv payload: U,
            extra: Note,
            invariant((self.tag == 0 && active(self.payload.a)) || (self.tag == 1 && active(self.payload.b)))
            pub match {{ A: a, B: b }}
        }}
        fn mk(c: bool) -> T {{
            if c {{ return T {{ tag: 0, payload: U {{ a: 5 }}, extra: note(11) }}; }}
            return T {{ tag: 1, payload: U {{ b: 0 }}, extra: note(11) }};
        }}
        class Wrap {{ guard: Note, inner: T }}
        fn wrap(c: bool) -> Wrap {{ return Wrap {{ guard: note(10), inner: mk(c) }}; }}
        class Armed {{ guard: Bomb, inner: T }}
        fn armed(c: bool) -> Armed {{ return Armed {{ guard: Bomb {{ field: 0 }}, inner: mk(c) }}; }}
        fn later() -> usize {{ observe(5); return 1; }}
        fn take(g: Note, n: usize, m: usize) -> usize {{ observe(4); return n + m; }}"
    );
    // ME27: after the payload moves to `n`, the discriminant remainder (11)
    // and then the wrapper remainder (10) are cleaned before the arm body;
    // the earlier argument waits for the call to consume it.
    run(
        &format!(
            "{shapes}
            fn main() -> usize {{
                return take(note(1), match wrap(true).inner {{ A(n) => {{ observe(3); n }}, B(_) => 0 }}, later());
            }}"
        ),
        Value::Integer(6, IntTy::Usize),
        &[11, 10, 3, 5, 4, 1],
    );
    // ME29: the wrapper remainder traps; the arm body, the later argument and
    // the earlier argument's cleanup never happen.
    trap(
        &format!(
            "{shapes}
            fn main() -> usize {{
                return take(note(1), match armed(true).inner {{ A(n) => {{ observe(3); n }}, B(_) => 0 }}, later());
            }}"
        ),
        "E4010",
        &[11, 8],
    );
    // ME28: Stage 0 reports a borrowed temporary operand as outside the
    // subset (E0002); naming the owner first is accepted.
    for borrow in ["&", "&mut "] {
        rejects(
            &format!(
                "{shapes}
                fn main() -> usize {{ match {borrow}mk(true) {{ A(n) => {{ observe(*n); }}, B(_) => {{}} }}; return 0; }}"
            ),
            "E0002",
        );
    }
    rejects(
        &format!(
            "{shapes}
            fn main() -> usize {{ let x = match &wrap(true).inner {{ A(n) => *n, B(_) => 0 }}; return x; }}"
        ),
        "E0002",
    );
    run(
        &format!(
            "{shapes}
            fn main() -> usize {{
                let mut m = mk(true);
                match &mut m {{ A(n) => {{ *n = 7; }}, B(_) => {{}} }};
                let x = match &m {{ A(n) => *n, B(_) => 0 }};
                observe(x);
                return x;
            }}"
        ),
        Value::Integer(7, IntTy::Usize),
        &[7, 11],
    );
}

#[test]
fn earlier_linear_operands_need_every_reachable_edge() {
    // ME22: the reachable return arm leaves the earlier ticket live.
    rejects(
        &format!(
            "{TICKET}
            fn consume(t: Ticket ~Live, n: u8) -> u8 {{ release(t); return n; }}
            fn f(o: Option<u8>) -> u8 {{
                return consume(issue(), match o {{ None => {{ return 0; }}, Some(n) => n }});
            }}"
        ),
        "E3002",
    );
    // When only Some can reach the match, the return arm has no runtime
    // obligation, yet it is still type checked.
    let source = format!(
        "{TICKET}
        fn consume(t: Ticket ~Live, n: u8) -> u8 {{ release(t); return n; }}
        fn main() -> u8 {{
            let o: Option<u8> = Some(4u8);
            return consume(issue(), match o {{ None => {{ return 0; }}, Some(n) => n }});
        }}"
    );
    let program = compile(&source).unwrap();
    assert_eq!(
        program.run("main", bindings(&source)).unwrap().value,
        Value::Integer(4, IntTy::U8)
    );
    rejects(
        &format!(
            "{TICKET}
            fn consume(t: Ticket ~Live, n: u8) -> u8 {{ release(t); return n; }}
            fn main() -> u8 {{
                let o: Option<u8> = Some(4u8);
                return consume(issue(), match o {{ None => {{ return true; }}, Some(n) => n }});
            }}"
        ),
        "E2001",
    );
}

#[test]
fn short_circuit_operands_run_only_on_their_edge() {
    // ME25: `&&` evaluates the match only after a true left operand, `||`
    // only after a false one; a skipped match neither runs nor cleans.
    run(
        &format!(
            "{NOTE}
            fn both(flag: bool, n: usize) -> bool {{
                return flag && match pick(n) {{ Some(x) => {{ observe(x.tag + 10); x.tag > 1 }}, None => false }};
            }}
            fn either(flag: bool, n: usize) -> bool {{
                return flag || match pick(n) {{ Some(x) => {{ observe(x.tag + 10); x.tag > 1 }}, None => false }};
            }}
            fn main() -> usize {{
                let mut r: usize = 0;
                if both(false, 2) {{ r = r + 1; }}
                if both(true, 2) {{ r = r + 10; }}
                if both(true, 0) {{ r = r + 100; }}
                if either(true, 3) {{ r = r + 1000; }}
                if either(false, 3) {{ r = r + 10000; }}
                return r;
            }}"
        ),
        Value::Integer(11010, IntTy::Usize),
        &[12, 2, 13, 3],
    );
    // After an earlier argument: the argument is created first, a skipped
    // match leaves it to the callee, and a return in the evaluated arm
    // cleans it (ME23 / ME25).
    run(
        &format!(
            "{NOTE}
            fn take(a: Note, b: bool) -> usize {{ observe(a.tag); if b {{ return 1; }} return 0; }}
            fn f(flag: bool, n: usize) -> usize {{
                return take(note(1), flag && match pick(n) {{ Some(x) => x.tag > 1, None => {{ return 7; }} }});
            }}
            fn main() -> usize {{ return f(false, 0) * 100 + f(true, 0) * 10 + f(true, 2); }}"
        ),
        Value::Integer(71, IntTy::Usize),
        &[1, 1, 1, 2, 1, 1],
    );
    // ME25: the return cleans the created earlier argument; the later linear
    // argument was never evaluated, so it has no cleanup or obligation.
    run(
        &format!(
            "{NOTE}{TICKET}
            fn take(a: Note, b: usize, t: Ticket ~Live) -> usize {{ release(t); return a.tag + b; }}
            fn f(o: Option<usize>) -> usize {{
                return take(note(1), match o {{ Some(n) => n, None => {{ return 9; }} }}, issue());
            }}
            fn main() -> usize {{ return f(None) * 10 + f(Some(2)); }}"
        ),
        Value::Integer(93, IntTy::Usize),
        &[1, 1],
    );
    // Nested: a match on the left of `&&`, another under the `||` on its
    // right; each runs only when the operators reach it.
    run(
        &format!(
            "{NOTE}
            fn mix(a: bool, n: usize) -> bool {{
                return match pick(n) {{ Some(x) => x.tag > 2, None => false }} && (a || match pick(n + 1) {{ Some(y) => y.tag > 3, None => false }});
            }}
            fn main() -> usize {{
                let mut r: usize = 0;
                if mix(false, 3) {{ r = r + 1; }}
                if mix(true, 3) {{ r = r + 10; }}
                if mix(false, 1) {{ r = r + 100; }}
                return r;
            }}"
        ),
        Value::Integer(11, IntTy::Usize),
        &[3, 4, 3, 1],
    );
}

#[test]
fn short_circuit_remainders_keep_their_full_expression() {
    // `$s = a` / `$s = b` would end the operand before the original full
    // expression: a remainder with cleanup on either side is rejected rather
    // than cleaned early (§2.3.1).
    for (body, at) in [
        ("return note(1).tag == 1 && match o { Some(_) => right(), None => right() };", "note(1).tag"),
        ("return note(1).tag == 1 || match o { Some(_) => right(), None => right() };", "note(1).tag"),
        (
            "return take(true && (match o { Some(_) => true, None => true } && note(1).tag == 1), note(2));",
            "note(1).tag",
        ),
    ] {
        let source = format!(
            "{NOTE}
            fn right() -> bool {{ observe(2); return true; }}
            fn take(a: bool, b: Note) -> bool {{ observe(3); return a; }}
            fn main() -> bool {{ let o: Option<u8> = None; {body} }}"
        );
        let error = rejects(&source, "E0002");
        assert_eq!(error.category, Category::Unsupported, "{body}");
        assert_eq!(error.span.offset, source.find(at).unwrap(), "{body}");
    }
    // A remainder outside the short circuit keeps the original boundary: it
    // is cleaned after the callee and its argument, also when its destructor
    // traps; a remainder without cleanup is accepted on either side.
    let prelude = format!(
        "{NOTE}
        class Bomb{{field:usize,drop(&mut self){{observe(8);let zero:i32=0;1/zero;}}}}
        fn bomb() -> Bomb {{ return Bomb{{field:0}}; }}
        type P = {{ x: usize }};
        fn p() -> P {{ return P {{ x: 1 }}; }}
        fn take(a: bool, b: Note) -> bool {{ observe(3); return a; }}"
    );
    run(
        &format!(
            "{prelude}
            fn main() -> bool {{
                let o: Option<u8> = None;
                let a = p().x == 1 && match o {{ Some(_) => false, None => p().x == 1 }};
                return take(a && match o {{ Some(_) => true, None => true }} && note(1).tag == 1, note(2));
            }}"
        ),
        Value::Boolean(true),
        &[3, 2, 1],
    );
    trap(
        &format!(
            "{prelude}
            fn main() -> bool {{
                let o: Option<u8> = None;
                return take(match o {{ Some(_) => true, None => true }} && bomb().field == 0, note(2));
            }}"
        ),
        "E4010",
        &[3, 2, 8],
    );
    // A destructor trapping at the exit of the evaluated arm stops there: the
    // earlier argument already in its hidden storage is not cleaned.
    trap(
        &format!(
            "{prelude}
            fn give(a: Note, b: bool) -> bool {{ return b; }}
            fn main() -> bool {{
                let o: Option<u8> = None;
                let flag = true;
                return give(note(1), flag && match o {{ Some(_) => true, None => {{ let b = bomb(); true }} }});
            }}"
        ),
        "E4010",
        &[8],
    );
}

#[test]
fn loop_conditions_run_every_round() {
    // The condition, with its arm locals and temporaries, runs before every
    // round and once more before the loop ends; with `&&` the match runs
    // only while the left operand holds.
    run(
        &format!(
            "{NOTE}
            fn main() -> usize {{
                let mut i: usize = 3;
                let mut total: usize = 0;
                while match pick(i) {{ Some(x) => {{ observe(x.tag + 10); true }}, None => false }} {{
                    total = total + i;
                    i = i - 1;
                }}
                let mut j: usize = 1;
                while j < 3 && match pick(j) {{ Some(x) => x.tag > 0, None => false }} {{ j = j + 1; }}
                return total * 10 + j;
            }}"
        ),
        Value::Integer(63, IntTy::Usize),
        &[13, 3, 12, 2, 11, 1, 1, 2],
    );
    // A return in a condition arm cleans the arm local, then the function
    // locals.
    run(
        &format!(
            "{NOTE}
            fn f(n: usize) -> usize {{
                let early = note(1);
                let mut i = n;
                while match pick(i) {{ Some(x) => x.tag > 2, None => {{ let inner = note(9); return 5; }} }} {{ i = i - 1; }}
                return i;
            }}
            fn main() -> usize {{ let a = f(4); let b = f(0); return a * 10 + b; }}"
        ),
        Value::Integer(25, IntTy::Usize),
        &[4, 3, 2, 1, 9, 1],
    );
    // A destructor traps when a condition arm exits: execution stops there.
    trap(
        &format!(
            "{NOTE}
            class Bomb{{field:usize,drop(&mut self){{observe(8);let zero:i32=0;1/zero;}}}}
            fn bomb() -> Bomb {{ return Bomb{{field:0}}; }}
            fn main() -> usize {{
                let early = note(1);
                let mut i: usize = 2;
                while match pick(i) {{ Some(x) => {{ let b = bomb(); x.tag > 1 }}, None => false }} {{ i = i - 1; }}
                return i;
            }}"
        ),
        "E4010",
        &[8],
    );
}

#[test]
fn condition_arms_accept_constructor_literals() {
    // The match braces delimit its arms, so a constructor there is not the
    // body of the enclosing condition; one written directly in the condition
    // still is (E0001).
    run(
        &format!(
            "{NOTE}
            type P = {{ x: usize }};
            fn main() -> usize {{
                let o: Option<usize> = Some(3);
                let mut i: usize = 0;
                while match o {{ Some(n) => {{ let z = Note {{ tag: n }}; i < 1 }}, None => false }} {{ i = i + 1; }}
                if match o {{ Some(n) => P {{ x: n }}.x == 3, None => false }} {{ i = i + 10; }}
                return i;
            }}"
        ),
        Value::Integer(11, IntTy::Usize),
        &[3, 3],
    );
    rejects(
        "type P = { x: usize }; fn main() { if P { x: 3 }.x == 3 {} }",
        "E0001",
    );
}

#[test]
fn while_let_values_run_every_round() {
    let prelude = format!(
        "{NOTE}
        class Bomb{{field:usize,drop(&mut self){{observe(8);let zero:i32=0;1/zero;}}}}
        fn next(i: usize) -> Option<usize> {{ if i < 3 {{ return Some(i); }} return None; }}"
    );
    // The value's arm locals end before each body; the last round's value
    // runs once more and leaves the loop.
    run(
        &format!(
            "{prelude}
            fn main() -> usize {{
                let mut i: usize = 0;
                let mut total: usize = 0;
                while let Some(n) = match next(i) {{
                    Some(k) => {{ let g = note(10 + k); Some(k * 2) }},
                    None => {{ observe(9); None }},
                }} {{
                    observe(n);
                    total = total + n;
                    i = i + 1;
                }}
                return total;
            }}"
        ),
        Value::Integer(6, IntTy::Usize),
        &[10, 0, 11, 2, 12, 4, 9],
    );
    // A payload with cleanup moves through the result into the loop binding,
    // which ends with each round.
    run(
        &format!(
            "{prelude}
            fn main() -> usize {{
                let mut i: usize = 3;
                let mut seen: usize = 0;
                while let Some(n) = match pick(i) {{ Some(n) => {{ observe(20 + n.tag); Some(n) }}, None => None }} {{
                    seen = seen + n.tag;
                    i = i - 1;
                }}
                return seen;
            }}"
        ),
        Value::Integer(6, IntTy::Usize),
        &[23, 3, 22, 2, 21, 1],
    );
    // The match as an operand of the value: its arm local ends before the
    // call, every round.
    run(
        &format!(
            "{prelude}
            fn main() -> usize {{
                let mut i: usize = 0;
                let mut total: usize = 0;
                while let Some(n) = next(match pick(i) {{ Some(g) => g.tag, None => 0 }}) {{
                    observe(40 + n);
                    total = total + n;
                    i = i + 1;
                }}
                return total;
            }}"
        ),
        Value::Integer(3, IntTy::Usize),
        &[40, 1, 41, 2, 42, 3],
    );
    // A return in the value's arm cleans its payload, then the function
    // local, and ends the loop with the function.
    run(
        &format!(
            "{prelude}
            fn f(limit: usize) -> usize {{
                let early = note(1);
                let mut i: usize = 0;
                while let Some(n) = match pick(i + 2) {{
                    Some(n) => {{ if n.tag > limit {{ return 7; }} Some(n) }},
                    None => None,
                }} {{
                    i = i + 1;
                }}
                return 0;
            }}
            fn main() -> usize {{ return f(3); }}"
        ),
        Value::Integer(7, IntTy::Usize),
        &[2, 3, 4, 1],
    );
    // A destructor in the value traps on the second round: no body runs
    // afterwards and nothing else is cleaned.
    trap(
        &format!(
            "{prelude}
            fn main() -> usize {{
                let early = note(1);
                let mut i: usize = 0;
                while let Some(n) = match next(i) {{
                    Some(k) => {{ if k == 1 {{ let b = Bomb {{ field: 0 }}; }} Some(k) }},
                    None => None,
                }} {{
                    observe(30 + n);
                    i = i + 1;
                }}
                return 0;
            }}"
        ),
        "E4010",
        &[30, 8],
    );
    // Only a `vec_pop` written directly as the value proves the vector empty
    // on the exit edge (L28); the None of a match result does not.
    rejects(
        &format!(
            "{TICKET}
            fn drain(v: Vec<Ticket +Live>, go: Option<u8>) -> u32 {{
                let mut v = v;
                let mut n: u32 = 0;
                while let Some(t) = match go {{ Some(_) => vec_pop(&mut v), None => vec_pop(&mut v) }} {{
                    release(t);
                    n = n + 1;
                }}
                vec_into_empty(v);
                return n;
            }}"
        ),
        "E3015",
    );
}

#[test]
fn builtin_operands_take_hidden_storage() {
    let prelude = format!(
        "{NOTE}
        fn keep(v: &mut Vec<usize>, x: usize) {{ match vec_try_push(v, x) {{ Some(_) => {{}}, None => {{}}, }}; }}"
    );
    // Operands before the match, references and locals alike, are evaluated
    // into hidden storage first, as for an ordinary call; each arm local
    // ends before the operation runs.
    run(
        &format!(
            "{prelude}
            fn main() -> usize {{
                let mut v = vec_new::<usize>();
                match vec_try_push(&mut v, match pick(3) {{ Some(n) => n.tag, None => 0 }}) {{ Some(_) => {{ return 100; }}, None => {{}}, }};
                let i: usize = 0;
                vec_set_copy(&mut v, i, match pick(0) {{ Some(n) => n.tag, None => 9 }});
                let x = vec_get_copy(&v, match pick(0) {{ Some(_) => 1, None => 0 }});
                let mut y: usize = 4;
                let old = replace(&mut y, match pick(2) {{ Some(n) => n.tag, None => 0 }});
                keep(&mut v, 1);
                return x * 1000 + y * 100 + old * 10 + vec_len(&v);
            }}"
        ),
        Value::Integer(9242, IntTy::Usize),
        &[3, 2],
    );
    // Element references from a hoisted slice operand stay usable after the
    // operation, shared and exclusive.
    run(
        &format!(
            "{prelude}
            fn main() -> usize {{
                let mut v = vec_new::<usize>();
                keep(&mut v, 3);
                keep(&mut v, 4);
                let s = vec_as_slice(&v);
                let r = slice_get(s, match pick(1) {{ Some(n) => n.tag, None => 0 }});
                let a = *r;
                let m = vec_as_mut_slice(&mut v);
                let w = slice_get_mut(m, match pick(0) {{ Some(n) => n.tag, None => 0 }});
                *w = a + 10;
                return vec_get_copy(&v, 0) * 10 + vec_len(&v);
            }}"
        ),
        Value::Integer(142, IntTy::Usize),
        &[1],
    );
    // An owned earlier operand moves into hidden storage like any other.
    run(
        &format!(
            "{prelude}
            fn main() -> u32 {{
                let size: usize = 8;
                if !block_layout_valid(size, match pick(0) {{ Some(_) => 3, None => 8 }}) {{ return 0; }}
                match heap_reserve::<u32>() {{
                    Some(slot) => {{
                        let o: Owned<u32> = heap_init(slot, match pick(5) {{ Some(_) => 40, None => 1 }});
                        return owned_into_inner(o) + 2;
                    }},
                    None => {{ return 1; }},
                }};
            }}"
        ),
        Value::Integer(42, IntTy::U32),
        &[5],
    );
    // An arm return ends the arm local, then the enclosing locals; the
    // hidden reference operand has no cleanup of its own.
    run(
        &format!(
            "{prelude}
            fn f(t: usize) -> usize {{
                let mut holder = note(1);
                let old = replace(&mut holder, match pick(t) {{ Some(n) => n, None => {{ let g = note(5); return 7; }} }});
                observe(old.tag + 10);
                return holder.tag;
            }}
            fn main() -> usize {{ return f(2) * 10 + f(0); }}"
        ),
        Value::Integer(27, IntTy::Usize),
        &[11, 1, 2, 5, 1],
    );
    // The earlier borrow is live while the match runs (§4.1, D019).
    rejects(
        &format!(
            "{prelude}
            fn main() -> usize {{
                let mut v = vec_new::<usize>();
                match vec_try_push(&mut v, match pick(vec_len(&v)) {{ Some(n) => n.tag, None => 0 }}) {{ Some(_) => {{}}, None => {{}}, }};
                return vec_len(&v);
            }}"
        ),
        "E3006",
    );
}

#[test]
fn other_positions_remain_unsupported() {
    for body in [
        // Calling or borrowing a match result, or assigning to it.
        "let r = &match o { Some(n) => n, None => 1 };",
        "match o { Some(n) => n, None => 1 } = 2;",
        // A remainder with cleanup would outlive its full expression.
        "let t = match o { Some(_) => note(1), None => note(2) }.tag;",
        "let t = take(note(1).tag, match o { Some(n) => n, None => 1 });",
    ] {
        let error = rejects(
            &format!(
                "{NOTE}
                fn take(a: usize, b: u8) -> usize {{ return a; }}
                fn main() {{ let o: Option<u8> = None; {body} }}"
            ),
            "E0002",
        );
        assert_eq!(error.category, Category::Unsupported, "{body}");
    }
    // A reference result waits for result borrow sources (ME13–ME15).
    let error = rejects(
        "fn main() {
            let o: Option<u8> = None;
            let v: u8 = 1;
            let r: &u8 = match o { Some(_) => &v, None => &v };
        }",
        "E0002",
    );
    assert_eq!(error.category, Category::Unsupported);
}

//! v0.4.30 (§2.6.1) value-producing `match` in Stage 0: the whole
//! initializer of `let`, the whole value of `return` or an assignment, an
//! expression statement, and the value tail of a match arm. Every runnable case runs
//! the interpreter and the actual C11 binary against hand-written events.
//! Other expression positions stay unsupported (E0002).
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
struct Pair { left: u32, right: u32 }
union Payload { number: u32, pair: Pair }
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
                union U {{ a: u8, b: bool }}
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
        "union U { x: i32, y: u8 }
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
fn other_positions_remain_unsupported() {
    for body in [
        "let x: u8 = id(match o { Some(n) => n, None => 1 });",
        "let x: u8 = match o { Some(n) => n, None => 1 } + 1;",
        "let x: u8 = 1 + match o { Some(n) => n, None => 1 };",
    ] {
        let error = rejects(
            &format!(
                "fn id(v: u8) -> u8 {{ return v; }}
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

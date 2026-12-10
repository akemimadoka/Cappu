//! B5 / R10: vectors of linear elements. Elements move in by `vec_try_push`
//! and out by `vec_pop` / `vec_swap_remove`; such a vector has no implicit
//! drop and is released only by `vec_into_empty` once its length is proven
//! zero (§2.3, L28).
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HostOp, Value},
    Category, IntTy,
};
use std::{collections::BTreeMap, process::Command};

const RESOURCE: &str = "linear concept Live {}
class Ticket {}
extern fn issue() -> Ticket +Live;
extern fn release(t: Ticket ~Live);
";

fn config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}

/// The interpreter and the actual native binary agree, and every issued
/// ticket is released.
fn parity(body: &str) -> Value {
    let source = format!("{RESOURCE}{body}");
    let program = compile(&source).unwrap();
    let binary = common::directory("linear vectors")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "linear_vectors.cappu",
            &binary,
            &BuildConfig {
                bindings: config().bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    let expected = program.run("main", config()).unwrap();
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8_lossy(&native.stdout).trim(),
        expected.to_json()
    );
    assert!(!expected.issued.is_empty());
    assert_eq!(expected.consumed.len(), expected.issued.len());
    expected.value
}

fn rejects(body: &str, category: Category, code: &str) {
    let Err(error) = compile(&format!("{RESOURCE}{body}")) else {
        panic!("accepted {body}");
    };
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
}

/// Pops every ticket and releases it, then consumes the vector, which the
/// loop's None edge proved empty (L28).
const DRAIN: &str = "fn drain(v: Vec<Ticket +Live>) -> u32 {
    let mut v = v;
    let mut n: u32 = 0;
    while let Some(t) = vec_pop(&mut v) {
        release(t);
        n = n + 1;
    }
    vec_into_empty(v);
    return n;
}
";

#[test]
fn tickets_move_through_a_vector_and_are_drained() {
    let value = parity(&format!(
        "{DRAIN}fn main() -> u32 {{
    let mut v: Vec<Ticket +Live> = vec_new::<Ticket +Live>();
    let mut i: u32 = 0;
    while i < 9 {{
        match vec_try_push(&mut v, issue()) {{
            Some(t) => {{ release(t); }},
            None => {{}},
        }};
        i = i + 1;
    }}
    return vec_len(&v) as u32 * 100 + drain(v);
}}"
    ));
    assert_eq!(value, Value::Integer(909, IntTy::U32));
}

#[test]
fn swap_remove_moves_one_element_out_by_value() {
    let value = parity(&format!(
        "{DRAIN}fn main() -> u32 {{
    let mut v = vec_new::<Ticket +Live>();
    let mut i: u32 = 0;
    while i < 4 {{
        match vec_try_push(&mut v, issue()) {{ Some(t) => {{ release(t); }}, None => {{}} }};
        i = i + 1;
    }}
    let t = vec_swap_remove(&mut v, 1usize);
    release(t);
    let last = vec_swap_remove(&mut v, 2usize);
    release(last);
    return vec_len(&v) as u32 * 10 + drain(v);
}}"
    ));
    assert_eq!(value, Value::Integer(22, IntTy::U32));
}

#[test]
fn a_fresh_or_drained_vector_is_released_directly() {
    let value = parity(&format!(
        "{DRAIN}fn main() -> u32 {{
    let v = vec_new::<Ticket +Live>();
    vec_into_empty(v);
    let mut w = vec_new::<Ticket +Live>();
    match vec_try_push(&mut w, issue()) {{ Some(t) => {{ release(t); }}, None => {{}} }};
    let mut count: u32 = 0;
    match vec_pop(&mut w) {{
        Some(t) => {{ release(t); count = count + 1; }},
        None => {{}},
    }};
    match vec_pop(&mut w) {{
        Some(t) => {{ release(t); count = count + 10 + drain(w); }},
        None => {{ vec_into_empty(w); }},
    }};
    return count;
}}"
    ));
    assert_eq!(value, Value::Integer(1, IntTy::U32));
}

#[test]
fn a_vector_with_linear_elements_has_no_implicit_drop() {
    for body in [
        // L28: the vector leaves scope still owning the ticket.
        "fn main() { let mut v = vec_new::<Ticket +Live>(); match vec_try_push(&mut v, issue()) { Some(t) => { release(t); }, None => {} }; }",
        // Even a provably empty vector is not implicitly dropped.
        "fn main() { let v = vec_new::<Ticket +Live>(); }",
        // Reassignment would drop the old vector.
        "fn main() { let mut v = vec_new::<Ticket +Live>(); v = vec_new::<Ticket +Live>(); vec_into_empty(v); }",
    ] {
        rejects(body, Category::InvalidProgram, "E3002");
    }
}

#[test]
fn into_empty_requires_a_proof_of_length_zero() {
    for body in [
        // After a push the length is unknown.
        "fn main() { let mut v = vec_new::<Ticket +Live>(); match vec_try_push(&mut v, issue()) { Some(t) => { release(t); }, None => {} }; vec_into_empty(v); }",
        // A parameter has an unknown length.
        "fn f(v: Vec<Ticket +Live>) { vec_into_empty(v); }",
        // Only the None edge of pop proves emptiness.
        "fn main() { let mut v = vec_new::<Ticket +Live>(); match vec_try_push(&mut v, issue()) { Some(t) => { release(t); }, None => {} }; match vec_pop(&mut v) { Some(t) => { release(t); vec_into_empty(v); }, None => { vec_into_empty(v); } }; }",
        // An exclusive borrow after the proof forgets it.
        "fn touch(v: &mut Vec<Ticket +Live>) {} fn main() { let mut v = vec_new::<Ticket +Live>(); touch(&mut v); vec_into_empty(v); }",
        // A join keeps the fact only when both edges prove it.
        "extern fn flip() -> bool; fn main() { let mut v = vec_new::<Ticket +Live>(); if flip() { match vec_try_push(&mut v, issue()) { Some(t) => { release(t); }, None => {} }; } vec_into_empty(v); }",
        // A loop backedge that pushes reaches the exit.
        "fn main() { let mut v = vec_new::<Ticket +Live>(); let mut i: u32 = 0; while i < 2 { match vec_try_push(&mut v, issue()) { Some(t) => { release(t); }, None => {} }; i = i + 1; } vec_into_empty(v); }",
    ] {
        rejects(body, Category::InvalidProgram, "E3015");
    }
}

#[test]
fn linear_elements_are_not_borrowed_in_place_yet() {
    for body in [
        "fn main() { let v = vec_new::<Ticket +Live>(); let s = vec_as_slice(&v); vec_into_empty(v); }",
        "fn main() { let mut v = vec_new::<Ticket +Live>(); let s = vec_as_mut_slice(&mut v); vec_into_empty(v); }",
        "fn f(s: &[Ticket +Live]) {}",
    ] {
        rejects(body, Category::Unsupported, "E0002");
    }
    // Copying a linear element out is a type error.
    rejects(
        "fn f(v: &Vec<Ticket +Live>) -> Ticket +Live { return vec_get_copy(v, 0usize); }",
        Category::InvalidProgram,
        "E2013",
    );
}

#[test]
fn l28_pops_and_rolls_back_every_ticket_before_into_empty() {
    // The L28 program with `abort` as the release: the loop's only exit is
    // the None edge of pop, so the vector reaches `vec_into_empty` empty.
    let value = parity(
        "fn main() -> u32 {
    let mut v: Vec<Ticket +Live> = vec_new::<Ticket +Live>();
    match vec_try_push(&mut v, issue()) { Some(t) => { release(t); }, None => {} };
    match vec_try_push(&mut v, issue()) { Some(t) => { release(t); }, None => {} };
    let mut n: u32 = 0;
    while let Some(p) = vec_pop(&mut v) {
        release(p);
        n = n + 1;
    }
    vec_into_empty(v);
    return n;
}",
    );
    assert_eq!(value, Value::Integer(2, IntTy::U32));
}

#[test]
fn while_let_checks_each_round_like_a_match_arm() {
    for (body, category, code) in [
        // The bound ticket must be disposed of before the backedge.
        (
            "fn main() { let mut v = vec_new::<Ticket +Live>(); while let Some(t) = vec_pop(&mut v) {} vec_into_empty(v); }",
            Category::InvalidProgram,
            "E3002",
        ),
        // A wildcard cannot discard a linear payload.
        (
            "fn main() { let mut v = vec_new::<Ticket +Live>(); while let Some(_) = vec_pop(&mut v) {} vec_into_empty(v); }",
            Category::InvalidProgram,
            "E3002",
        ),
        // Only the vector popped by the scrutinee is proven empty.
        (
            "fn main() { let mut v = vec_new::<Ticket +Live>(); let mut w = vec_new::<Ticket +Live>(); match vec_try_push(&mut w, issue()) { Some(t) => { release(t); }, None => {} }; while let Some(t) = vec_pop(&mut v) { release(t); } vec_into_empty(v); vec_into_empty(w); }",
            Category::InvalidProgram,
            "E3015",
        ),
        // The scrutinee must be the logical Option.
        (
            "fn main() { let mut x: u32 = 0; while let Some(t) = x { } }",
            Category::InvalidProgram,
            "E2001",
        ),
    ] {
        rejects(body, category, code);
    }
    // The None edge proves emptiness even after the body pushed.
    compile(&format!(
        "{RESOURCE}fn main() {{ let mut v = vec_new::<Ticket +Live>(); let mut once = true; while let Some(t) = vec_pop(&mut v) {{ if once {{ once = false; match vec_try_push(&mut v, t) {{ Some(u) => {{ release(u); }}, None => {{}} }}; }} else {{ release(t); }} }} vec_into_empty(v); }}"
    ))
    .unwrap();
}

#[test]
fn while_let_runs_over_copy_payloads() {
    let source = "fn main() -> u32 {
    let mut v = vec_new::<u32>();
    let mut i: u32 = 1;
    while i < 5 {
        match vec_try_push(&mut v, i) { Some(_) => {}, None => {} };
        i = i + 1;
    }
    let mut total: u32 = 0;
    while let Some(x) = vec_pop(&mut v) {
        total = total * 10 + x;
    }
    vec_into_empty(v);
    return total;
}";
    let program = compile(source).unwrap();
    assert_eq!(
        program.run("main", Config::default()).unwrap().value,
        Value::Integer(4321, IntTy::U32)
    );
    let binary =
        common::directory("linear vectors").join(format!("copy{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("copy.cappu", &binary, &BuildConfig::default())
        .unwrap();
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8_lossy(&native.stdout).trim(),
        program.run("main", Config::default()).unwrap().to_json()
    );
}

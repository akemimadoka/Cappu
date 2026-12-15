//! B5 / R10: vectors of linear elements. Elements move in by `vec_try_push`
//! and out by `vec_pop` / `vec_swap_remove`; such a vector has no implicit
//! drop and is released only by `vec_into_empty` once its length is proven
//! zero (§2.3, L28).
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HostOp, Outcome, Value},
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
    run_both(body).value
}

fn run_both(body: &str) -> Outcome {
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
    expected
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

/// Pushes three tickets; a ticket the vector could not take is released.
const FILL: &str = "fn fill() -> Vec<Ticket +Live> {
    let mut v: Vec<Ticket +Live> = vec_new::<Ticket +Live>();
    let mut i: u32 = 0;
    while i < 3 {
        match vec_try_push(&mut v, issue()) { Some(t) => { release(t); }, None => {} };
        i = i + 1;
    }
    return v;
}
";

#[test]
fn linear_elements_are_viewed_through_shared_slices() {
    // A shared view cannot consume an element or change its capabilities,
    // so linear elements are viewed in place; the vector is still drained
    // after the last use of the view (L21).
    let value = parity(&format!(
        "{DRAIN}{FILL}fn live(t: &Ticket +Live) -> u32 {{ return 10; }}
fn count<T>(s: &[T]) -> usize {{ return slice_len(s); }}
fn main() -> u32 {{
    let v = fill();
    let s = vec_as_slice(&v);
    let tail = slice_subslice(s, 1, 3);
    let seen = live(slice_get(s, 0)) + live(slice_get(tail, 1)) + (count(s) as u32) + (count(tail) as u32);
    return seen * 10 + drain(v);
}}"
    ));
    assert_eq!(value, Value::Integer(253, IntTy::U32));
}

#[test]
fn shared_views_of_linear_elements_keep_the_vector_frozen() {
    for (body, code) in [
        // The vector cannot change while a view is live.
        ("fn main() { let mut v = fill(); let s = vec_as_slice(&v); match vec_pop(&mut v) { Some(t) => { release(t); }, None => {} }; let n = slice_len(s); drain(v); }", "E3006"),
        ("fn main() { let v = fill(); let s = vec_as_slice(&v); drain(v); let n = slice_len(s); }", "E3006"),
        // An element is never moved out through the view.
        ("fn main() { let v = fill(); let r = slice_get(vec_as_slice(&v), 0); release(*r); drain(v); }", "E3005"),
        ("fn main() { let v = fill(); let t = *slice_get(vec_as_slice(&v), 0); release(t); drain(v); }", "E3005"),
        // A shared parameter cannot consume a capability.
        ("extern fn zap(t: &Ticket ~Live); fn main() {}", "E2002"),
    ] {
        let Err(error) = compile(&format!("{RESOURCE}{DRAIN}{FILL}{body}")) else {
            panic!("accepted {body}");
        };
        assert_eq!(
            (error.category, error.code),
            (Category::InvalidProgram, code),
            "{body}: {error:?}"
        );
    }
}

/// Calls through exclusive element views keep the element's fixed type on
/// every exit (L21).
const IN_PLACE: &str = "fn touch(p: &mut Ticket +Live) {}
fn exchange(slot: &mut Ticket +Live, incoming: Ticket +Live) -> Ticket +Live
ensures ownership { return <- slot; slot <- incoming; }
{ return replace(slot, incoming); }
fn renew(p: &mut Ticket +Live, incoming: Ticket +Live)
ensures ownership { consume p ~Live; p <- incoming; }
{ let old = replace(p, incoming); release(old); }
fn view(p: &mut Ticket +Live) -> &mut Ticket +Live ensures borrows { return <- p; } { return p; }
";

#[test]
fn linear_elements_are_exchanged_in_place_through_exclusive_views() {
    // Tickets 0, 1, 2 fill the vector. Slot 1 is exchanged for 3 and slot 2
    // renewed with 4; the swap gives [4, 3, 0]; the tail loop replaces 3 and
    // 0 with 5 and 6; the drain pops 6, 5, 4.
    let outcome = run_both(&format!(
        "{IN_PLACE}{DRAIN}{FILL}fn refresh(s: &mut [Ticket +Live]) -> u32 {{
    let mut i: usize = 0;
    while i < slice_len(s) {{
        let old = replace(slice_get_mut(s, i), issue());
        release(old);
        i = i + 1;
    }}
    return i as u32;
}}
fn flip<T>(s: &mut [T]) {{ let n = slice_len(s); slice_swap(s, 0, n - 1); }}
fn main() -> u32 {{
    let mut v = fill();
    let s = vec_as_mut_slice(&mut v);
    touch(slice_get_mut(s, 0));
    let old = exchange(slice_get_mut(s, 1), issue());
    release(old);
    renew(slice_get_mut(s, 2), issue());
    flip(s);
    let n = refresh(slice_subslice_mut(s, 1, 3));
    return n * 10 + drain(v);
}}"
    ));
    assert_eq!(outcome.value, Value::Integer(23, IntTy::U32));
    assert_eq!(outcome.consumed, [1, 2, 3, 0, 6, 5, 4]);
}

#[test]
fn exclusive_element_views_keep_the_fixed_element_type() {
    const WIDE: &str = "linear concept Extra {}
extern fn wide() -> Ticket +Live +Extra;
extern fn release_wide(t: Ticket ~Live ~Extra);
";
    let wide = "let mut v = vec_new::<Ticket +Live +Extra>();
match vec_try_push(&mut v, wide()) { Some(t) => { release_wide(t); }, None => {} };
let s = vec_as_mut_slice(&mut v);";
    let empty = "while let Some(t) = vec_pop(&mut v) { release_wide(t); } vec_into_empty(v);";
    for (body, code) in [
        // An in-place call needs only the capabilities it names.
        (format!("fn main() {{ {wide} touch(slice_get_mut(s, 0)); {empty} }}"), None),
        // A whole-element exchange must install the complete element type;
        // a narrowed view or interface cannot authorize it.
        (format!("fn main() {{ {wide} let old = exchange(slice_get_mut(s, 0), issue()); release(old); {empty} }}"), Some("E2001")),
        (format!("fn main() {{ {wide} let old = replace(view(slice_get_mut(s, 0)), issue()); release(old); {empty} }}"), Some("E2001")),
        ("fn main() -> u32 { let mut v = fill(); let s = vec_as_mut_slice(&mut v); let old = replace(slice_get_mut(s, 0), wide()); release_wide(old); return drain(v); }".into(), Some("E2001")),
        // The vector and the other elements are frozen while a view is live.
        ("fn main() -> u32 { let mut v = fill(); let s = vec_as_mut_slice(&mut v); let e = slice_get_mut(s, 0); let n = vec_len(&v); touch(e); return drain(v); }".into(), Some("E3006")),
        ("fn main() -> u32 { let mut v = fill(); let s = vec_as_mut_slice(&mut v); let a = slice_get_mut(s, 0); let b = slice_get_mut(s, 1); touch(a); touch(b); return drain(v); }".into(), Some("E3006")),
        // An ordinary `&mut` parameter still needs a storage summary.
        ("fn bad(p: &mut Ticket +Live) { let old = replace(p, issue()); release(old); }".into(), Some("E2011")),
    ] {
        let source = format!("{RESOURCE}{WIDE}{IN_PLACE}{DRAIN}{FILL}{body}");
        match (compile(&source), code) {
            (Ok(_), None) => {}
            (Err(error), Some(code)) => assert_eq!(
                (error.category, error.code),
                (Category::InvalidProgram, code),
                "{body}: {error:?}"
            ),
            (result, _) => panic!("{body}: {:?}", result.err()),
        }
    }
    // Overwriting an element would drop the old ticket; `replace` hands it
    // back (L96 ⑤). Moving an element out leaves a hole: use swap_remove.
    rejects(
        &format!("{IN_PLACE}{DRAIN}{FILL}fn main() -> u32 {{ let mut v = fill(); let s = vec_as_mut_slice(&mut v); let e = slice_get_mut(s, 0); *e = issue(); return drain(v); }}"),
        Category::InvalidProgram,
        "E3002",
    );
    rejects(
        &format!("{IN_PLACE}{DRAIN}{FILL}fn main() -> u32 {{ let mut v = fill(); let s = vec_as_mut_slice(&mut v); let e = slice_get_mut(s, 0); release(*e); return drain(v); }}"),
        Category::Unsupported,
        "E0002",
    );
    // Copying a linear element out is a type error.
    rejects(
        "fn f(v: &Vec<Ticket +Live>) -> Ticket +Live { return vec_get_copy(v, 0usize); }",
        Category::InvalidProgram,
        "E2013",
    );
}

#[test]
fn inputs_moved_into_borrowed_containers_are_unsupported() {
    // L58: stash / enqueue into borrowed dynamic storage is not illegal, but
    // Stage 0 has no container destination summary to route the input there.
    for body in [
        "fn enqueue(v: &mut Vec<Ticket +Live>, t: Ticket +Live) { match vec_try_push(v, t) { Some(x) => { release(x); }, None => {} }; }",
        "fn put(v: &mut Vec<Ticket +Live>, x: Ticket +Live) -> Option<Ticket +Live> { return vec_try_push(v, x); }",
        "fn put<T>(v: &mut Vec<T>, x: T) -> Option<T> { return vec_try_push(v, x); }",
        "fn rot(s: &mut [Ticket +Live], x: Ticket +Live) -> Ticket +Live { return replace(slice_get_mut(s, 0), x); }",
        "fn rot(s: &mut [Ticket +Live], x: Ticket +Live) { let old = replace(slice_get_mut(s, 0), x); release(old); }",
        "fn rot(s: &mut [Ticket +Live], x: Ticket +Live) -> Ticket +Live { return exchange(slice_get_mut(s, 0), x); }",
    ] {
        rejects(&format!("{IN_PLACE}{body}"), Category::Unsupported, "E0002");
    }
    // Fresh values and droppable inputs move in freely.
    for body in [
        "fn refill(v: &mut Vec<Ticket +Live>) { match vec_try_push(v, issue()) { Some(x) => { release(x); }, None => {} }; }",
        "fn add(v: &mut Vec<u32>, x: u32) { match vec_try_push(v, x) { Some(_) => {}, None => {} }; }",
    ] {
        compile(&format!("{RESOURCE}{body}")).unwrap();
    }
    // Without dynamic storage that can hold it, a missing route is an error.
    for body in [
        "fn f(t: Ticket +Live) {}",
        "fn f(v: &mut Vec<u32>, t: Ticket +Live) {}",
        "fn f(v: &Vec<Ticket +Live>, t: Ticket +Live) {}",
        "fn f(p: &mut Ticket +Live, t: Ticket +Live) {}",
    ] {
        rejects(body, Category::InvalidProgram, "E2009");
    }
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

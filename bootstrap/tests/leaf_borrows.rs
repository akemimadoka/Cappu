//! Per-leaf borrow sources of record results (D077, v0.4.36): every
//! reference leaf names its own `return.path <- source`, the definition
//! returns exactly those places, and the caller reborrows each argument
//! place separately.
mod common;
use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, Value},
    Category, IntTy,
};
use std::process::Command;

fn parity(source: &str, value: Value) {
    let program = compile(source).unwrap();
    let output =
        common::directory("leaf borrows").join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("leaves.cappu", &output, &BuildConfig::default())
        .unwrap();
    let expected = program.run("main", Config::default()).unwrap();
    assert_eq!(expected.value, value);
    let actual = Command::new(output).output().unwrap();
    assert!(
        actual.status.success(),
        "{}",
        String::from_utf8_lossy(&actual.stderr)
    );
    assert_eq!(
        String::from_utf8(actual.stdout).unwrap().trim(),
        expected.to_json()
    );
}

#[track_caller]
fn rejects(source: &str, category: Category, code: &str) {
    let error = compile(source).unwrap_err();
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
}

const TYPES: &str = "type P = { x: i32, y: i32, v: Vec<u8> };
type View = { name: &[u8], count: i32, x: &i32 };
type Pair = { a: &mut i32, b: &mut i32 };
type Two = { a: &i32, b: &i32 };
type Nest = { inner: Pair, s: &mut [u8], t: &[u8] };
fn set(q: &mut i32, v: i32) { *q = v; }
fn push(v: &mut Vec<u8>, x: u8) { match vec_try_push(v, x) { Some(_) => {}, None => {} }; }";

const LEAVES: &str = "
fn view(p: &P) -> View ensures borrows { return.name <- p.v; return.x <- p.x; } {
    return View { name: vec_as_slice(&p.v), count: 2, x: &p.x };
}
fn pair(p: &mut P) -> Pair ensures borrows { return.a <- p.x; return.b <- p.y; } {
    return Pair { a: &mut p.x, b: &mut p.y };
}
fn both(p: &P, q: &P) -> Two ensures borrows { return.a <- p.x; return.b <- q.y; } {
    return Two { a: &p.x, b: &q.y };
}
fn second(p: &mut P) -> &mut i32 ensures borrows { return <- p.y; } { return &mut p.y; }
fn swapped(p: &mut P) -> Pair ensures borrows { return.b <- p.x; return.a <- p.y; } {
    let h = pair(p);
    return Pair { a: h.b, b: h.a };
}
fn nest(p: &mut P, s: &mut [u8], t: &[u8]) -> Nest
ensures borrows { return.inner.a <- p.x; return.inner.b <- p.y; return.s <- s; return.t <- t; } {
    return Nest { inner: pair(p), s: s, t: t };
}";

#[test]
fn record_results_reborrow_each_leaf_source() {
    parity(
        &format!(
            "{TYPES}{LEAVES}
fn main() -> i32 {{
    let mut p = P {{ x: 3, y: 4, v: vec_new() }};
    push(&mut p.v, 7);
    let v = view(&p);
    let k = *v.x + v.count + (slice_len(v.name) as i32);
    let h = pair(&mut p);
    let a = h.a;
    *a = 10;
    set(h.b, 20);
    *a = 11;
    let g = swapped(&mut p);
    set(g.a, 100);
    let mut q = P {{ x: 1, y: 2, v: vec_new() }};
    let mut w = vec_new::<u8>();
    push(&mut w, 5);
    push(&mut w, 6);
    let n = nest(&mut q, vec_as_mut_slice(&mut w), vec_as_slice(&p.v));
    set(n.inner.b, 30);
    slice_swap(n.s, 0, 1);
    let t = slice_len(n.t) as i32;
    return k + p.x + p.y + q.y + t + (vec_get_copy(&w, 0) as i32);
}}"
        ),
        // k = 3 + 2 + 1; p.x = 11, p.y = 100; q.y = 30; t = 1; w[0] = 6.
        Value::Integer(154, IntTy::I32),
    );
}

#[test]
fn leaf_loans_keep_the_argument_lock_until_the_last_leaf_use() {
    for body in [
        // The record still uses the x leaf after the conflicting write.
        "let v = view(&p); p.x = 1; let k = *v.x;",
        // A slice leaf taken out keeps its Vec source frozen.
        "let v = view(&p); let n = v.name; push(&mut p.v, 1); let k = slice_len(n);",
        // An exclusive leaf blocks reads of its source while it lives.
        "let h = pair(&mut p); let a = h.a; let k = p.x; *a = 2;",
        // Like a direct return (L61), a live leaf keeps the argument's lock,
        // so sibling fields of the source stay frozen (L100 case 1).
        "let v = view(&p); p.y = 9; let k = slice_len(v.name);",
        "let h = pair(&mut p); let a = h.a; p.v = vec_new(); *a = 2;",
        // A copy of the whole record keeps every leaf loan.
        "let h = pair(&mut p); let g = h; let a = g.a; *a = 1; let k = p.y; set(g.b, 3);",
        // So does a later copy of the whole record.
        "let v = view(&p); p.x = 1; let w = v; let k = w.count;",
        // Two sources: writing the source of the leaf still in use.
        "let mut q = P { x: 1, y: 2, v: vec_new() }; let v = both(&p, &q); q.y = 0; let k = *v.b;",
        "let mut q = P { x: 1, y: 2, v: vec_new() }; let v = both(&p, &q); let mut i = 0; \
         while i < 2 { let k = *v.b; q.y = i; i = i + 1; }",
        // A leaf passed as an operand locks its ancestors while the later
        // operands are evaluated.
        "let h = pair(&mut p); set(h.b, p.x);",
        "let h = pair(&mut p); let old = replace(h.b, p.x);",
        "let r = second(&mut p); set(r, p.x);",
    ] {
        rejects(
            &format!(
                "{TYPES}{LEAVES}\nfn main() {{ let mut p = P {{ x: 3, y: 4, v: vec_new() }}; {body} }}"
            ),
            Category::InvalidProgram,
            "E3006",
        );
    }
    parity(
        &format!(
            "{TYPES}{LEAVES}
fn main() -> i32 {{
    let mut p = P {{ x: 3, y: 4, v: vec_new() }};
    let v = view(&p);
    let k = *v.x;
    p.x = 1;
    let h = pair(&mut p);
    let a = h.a;
    *a = 2;
    return k + p.x;
}}"
        ),
        Value::Integer(5, IntTy::I32),
    );
    // Each leaf ends at its own last use, independent of its siblings.
    parity(
        &format!(
            "{TYPES}{LEAVES}
fn main() -> i32 {{
    let mut p = P {{ x: 3, y: 4, v: vec_new() }};
    let mut q = P {{ x: 1, y: 2, v: vec_new() }};
    let v = both(&p, &q);
    let b = *v.b;
    let mut i = 0;
    let mut s = 0;
    while i < 2 {{ s = s + *v.a; q.y = i; i = i + 1; }}
    let x = p.x;
    let h = pair(&mut p);
    set(h.b, x);
    return b + s + q.y + p.y;
}}"
        ),
        Value::Integer(12, IntTy::I32),
    );
}

#[test]
fn definitions_return_exactly_the_declared_leaves() {
    for (function, code) in [
        // Wrong source path for a leaf.
        (
            "fn f(p: &P) -> View ensures borrows { return.name <- p.v; return.x <- p.y; } \
          { return View { name: vec_as_slice(&p.v), count: 2, x: &p.x }; }",
            "E3010",
        ),
        // Swapped exclusive leaves.
        (
            "fn f(p: &mut P) -> Pair ensures borrows { return.a <- p.x; return.b <- p.y; } \
          { return Pair { a: &mut p.y, b: &mut p.x }; }",
            "E3010",
        ),
        // Leaf from another parameter.
        (
            "fn f(p: &P, q: &P) -> View ensures borrows { return.name <- p.v; return.x <- q.x; } \
          { return View { name: vec_as_slice(&q.v), count: 2, x: &q.x }; }",
            "E3010",
        ),
        // A missing leaf.
        (
            "fn f(p: &P) -> View ensures borrows { return.name <- p.v; } \
          { return View { name: vec_as_slice(&p.v), count: 2, x: &p.x }; }",
            "E2010",
        ),
        // A non-reference leaf.
        (
            "fn f(p: &P) -> View ensures borrows { return.name <- p.v; return.x <- p.x; \
          return.count <- p.x; } { return View { name: vec_as_slice(&p.v), count: 2, x: &p.x }; }",
            "E2010",
        ),
        // A duplicate leaf.
        (
            "fn f(p: &P) -> View ensures borrows { return.x <- p.x; return.x <- p.x; \
          return.name <- p.v; } { return View { name: vec_as_slice(&p.v), count: 2, x: &p.x }; }",
            "E2010",
        ),
        // A whole-result source for a record result.
        (
            "fn f(p: &P) -> View ensures borrows { return <- p; } \
          { return View { name: vec_as_slice(&p.v), count: 2, x: &p.x }; }",
            "E2010",
        ),
        // A whole-result source mixed with leaves.
        (
            "fn f(p: &P) -> View ensures borrows { return <- p; return.x <- p.x; } \
          { return View { name: vec_as_slice(&p.v), count: 2, x: &p.x }; }",
            "E2010",
        ),
        // Overlapping exclusive leaves of one source.
        (
            "fn f(p: &mut P) -> Pair ensures borrows { return.a <- p.x; return.b <- p.x; } \
          { return Pair { a: &mut p.x, b: &mut p.y }; }",
            "E2010",
        ),
        (
            "fn f(p: &mut P) -> Pair ensures borrows { return.a <- p; return.b <- p.x; } \
          { return Pair { a: &mut p.x, b: &mut p.y }; }",
            "E2010",
        ),
        // An exclusive leaf from a shared parameter.
        (
            "fn f(p: &P) -> Pair ensures borrows { return.a <- p.x; return.b <- p.y; } \
          { return Pair { a: &mut p.x, b: &mut p.y }; }",
            "E2010",
        ),
        // An exclusive slice leaf must name a whole &mut [T] parameter.
        (
            "fn f(p: &mut P, t: &[u8]) -> Nest ensures borrows { return.inner.a <- p.x; \
          return.inner.b <- p.y; return.s <- p.v; return.t <- t; } \
          { return Nest { inner: pair(p), s: vec_as_mut_slice(&mut p.v), t: t }; }",
            "E2010",
        ),
        (
            "fn f(p: &mut P, s: &mut [u8], t: &[u8]) -> Nest ensures borrows { \
          return.inner.a <- p.x; return.inner.b <- p.y; return.s <- t; return.t <- s; } \
          { return Nest { inner: pair(p), s: s, t: t }; }",
            "E2010",
        ),
        // Leaves on a direct reference result.
        (
            "fn f(p: &P) -> &i32 ensures borrows { return.x <- p.x; } { return &p.x; }",
            "E2010",
        ),
    ] {
        rejects(
            &format!("{TYPES}\nfn pair(p: &mut P) -> Pair ensures borrows {{ return.a <- p.x; \
                      return.b <- p.y; }} {{ return Pair {{ a: &mut p.x, b: &mut p.y }}; }}\n{function}"),
            Category::InvalidProgram,
            code,
        );
    }
    // Records reaching references through Option stay outside this subset.
    rejects(
        "type O = { a: Option<&i32> };
fn f(p: &i32) -> O ensures borrows { return.a <- p; } { return O { a: Some(p) }; }",
        Category::Unsupported,
        "E0002",
    );
}

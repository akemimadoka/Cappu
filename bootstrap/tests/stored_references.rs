//! Shared references stored in transparent records (§3.3 item 1): the
//! record keeps every stored loan until its own last use and that of any
//! reference copied out of it.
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
    let output = common::directory("stored references")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("stored.cappu", &output, &BuildConfig::default())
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

const TYPES: &str = "type P = { x: i32, y: i32 };
type View = { a: &i32, b: &i32, n: i32 };
type Outer = { v: View, tag: &[u8], k: u8 };
type Q = { n: i32, v: Vec<i32> };
type One = { a: &i32 };";

#[test]
fn stored_shared_references_read_through_records_and_copies() {
    parity(
        &format!(
            "{TYPES}
fn pick(c: bool, p: &P, q: &P) -> i32 {{
    if c {{ let v = View {{ a: &p.x, b: &q.y, n: 1 }}; return *v.a + *v.b + v.n; }}
    let v = View {{ a: &q.x, b: &p.y, n: 2 }};
    return *v.a + *v.b + v.n;
}}
fn main() -> i32 {{
    let mut p = P {{ x: 3, y: 4 }};
    let q = P {{ x: 10, y: 20 }};
    let v = View {{ a: &p.x, b: &q.y, n: 1 }};
    let o = Outer {{ v: v, tag: b\"hi\", k: 7 }};
    let r = o.v.a;
    let w = v;
    let mut i = 0;
    while i < 3 {{ p.y = p.y + *w.b; i = i + 1; }}
    let s = slice_len(o.tag);
    return *r + *w.b + w.n + o.v.n + p.y + pick(true, &p, &q) + pick(false, &p, &q)
        + (s as i32) + (o.k as i32);
}}"
        ),
        Value::Integer(198, IntTy::I32),
    );
}

#[test]
fn stored_loans_end_at_the_last_use_of_the_record_and_its_copies() {
    parity(
        &format!(
            "{TYPES}
fn main() -> i32 {{
    let mut p = P {{ x: 3, y: 4 }};
    let v = One {{ a: &p.x }};
    let k = *v.a;
    p.x = 5;
    let h = Q {{ n: 1, v: vec_new() }};
    let u = One {{ a: &h.n }};
    let m = *u.a;
    let h2 = h;
    return k + p.x + m;
}}"
        ),
        Value::Integer(9, IntTy::I32),
    );
    for body in [
        // The record itself is still used after the conflicting write.
        "let mut p = P { x: 3, y: 4 }; let v = One { a: &p.x }; p.x = 5; let k = *v.a;",
        // A reference copied out of the record keeps the loan.
        "let mut p = P { x: 3, y: 4 }; let v = One { a: &p.x }; let r = v.a; p.x = 5; let k = *r;",
        // A copy of the whole record keeps it too.
        "let mut p = P { x: 3, y: 4 }; let v = One { a: &p.x }; let w = v; p.x = 5; let k = *w.a;",
        // Moving a non-Copy source while the record lives.
        "let h = Q { n: 1, v: vec_new() }; let u = One { a: &h.n }; let h2 = h; let m = *u.a;",
        // A write in a loop before the record's last use.
        "let mut p = P { x: 3, y: 4 }; let v = One { a: &p.x }; let mut j = 0; \
         while j < 3 { p.x = j; j = j + 1; } let k = *v.a;",
    ] {
        rejects(
            &format!("{TYPES}\nfn main() {{ {body} }}"),
            Category::InvalidProgram,
            "E3006",
        );
    }
}

#[test]
fn other_stored_reference_forms_remain_outside_the_slice() {
    for source in [
        "class C { pub a: &i32 }",
        "type E = { a: &mut i32 };",
        "type U = union { a: &i32, b: i32 };",
        "type Box<T> = { v: T };\nfn main() { let x = 1; let b = Box::<One> { v: One { a: &x } }; }",
        "fn f(p: &P) -> One { return One { a: &p.x }; }",
        "fn f(v: One) -> i32 { return *v.a; }",
        "fn main() { let x = 1; let mut v = One { a: &x }; }",
        "fn main() { let x = 1; let o = Some(One { a: &x }); }",
        "fn main() { let v = vec_new::<One>(); }",
    ] {
        rejects(
            &format!("{TYPES}\n{source}\nfn main2() {{}}"),
            Category::Unsupported,
            "E0002",
        );
    }
}

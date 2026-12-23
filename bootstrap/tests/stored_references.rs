//! References stored in transparent records (§3.3 item 1): the record
//! keeps every stored loan until its own last use and that of any copy or
//! reference taken out of it; exclusive fields hold their loans one by one.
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

const SPLIT: &str = "type P = { x: i32, y: i32 };
type H = { l: &mut i32, r: &mut i32 };
type S = { a: &mut [u32], n: u32 };
fn set(q: &mut i32, v: i32) { *q = v; }
fn push(v: &mut Vec<u32>, x: u32) { match vec_try_push(v, x) { Some(_) => {}, None => {} }; }";

#[test]
fn exclusive_fields_hold_their_loans_field_by_field() {
    parity(
        &format!(
            "{SPLIT}
fn main() -> i32 {{
    let mut p = P {{ x: 1, y: 2 }};
    let h = H {{ l: &mut p.x, r: &mut p.y }};
    let l = h.l;
    *l = 5;
    let k = p.x;
    p.x = 6;
    set(h.r, 20);
    let mut v = vec_new::<u32>();
    push(&mut v, 4);
    push(&mut v, 9);
    let s = S {{ a: vec_as_mut_slice(&mut v), n: 1 }};
    let a = s.a;
    slice_swap(a, 0, 1);
    return k + p.y + (vec_get_copy(&v, 0) as i32) + (s.n as i32);
}}"
        ),
        Value::Integer(35, IntTy::I32),
    );
    for (body, code) in [
        // Two exclusive fields over one place.
        (
            "let mut p = P { x: 1, y: 2 }; let h = H { l: &mut p.x, r: &mut p.x };",
            "E3006",
        ),
        // An unmoved field holds its loan until that field's last use.
        (
            "let mut p = P { x: 1, y: 2 }; let h = H { l: &mut p.x, r: &mut p.y }; \
          let k = p.x; set(h.l, 1);",
            "E3006",
        ),
        // The moved-out reference keeps its loan; the other field too.
        (
            "let mut p = P { x: 1, y: 2 }; let h = H { l: &mut p.x, r: &mut p.y }; \
          let l = h.l; let k = p.y; set(h.r, 1); *l = 2;",
            "E3006",
        ),
        // The vector stays exclusively borrowed by the stored slice.
        (
            "let mut v = vec_new::<u32>(); let s = S { a: vec_as_mut_slice(&mut v), n: 1 }; \
          push(&mut v, 5); let a = s.a;",
            "E3006",
        ),
        // A record with exclusive fields is not Copy.
        (
            "let mut p = P { x: 1, y: 2 }; let h = H { l: &mut p.x, r: &mut p.y }; \
          let g = h; let l = h.l;",
            "E3001",
        ),
    ] {
        rejects(
            &format!("{SPLIT}\nfn main() {{ {body} }}"),
            Category::InvalidProgram,
            code,
        );
    }
    // Writing through a stored exclusive reference in place needs a
    // two-level place; move the reference out first.
    rejects(
        &format!("{SPLIT}\nfn main() {{ let mut p = P {{ x: 1, y: 2 }}; let h = H {{ l: &mut p.x, r: &mut p.y }}; *h.l = 5; }}"),
        Category::Unsupported,
        "E0002",
    );
}

#[test]
fn optional_references_hold_their_loan_until_the_last_use() {
    parity(
        "type P = { x: i32, y: i32 };
fn main() -> i32 {
    let mut p = P { x: 1, y: 2 };
    let o = Some(&p.x);
    let c = o;
    let mut i = 0;
    while i < 3 { p.y = p.y + match c { Some(r) => *r, None => 0 }; i = i + 1; }
    let k = match o { Some(r) => *r, None => 0 };
    p.x = 9;
    let e = Some(&mut p.x);
    match e { Some(r) => { *r = *r + 1; }, None => {} };
    let n: Option<&i32> = None;
    let s = Some(b\"abc\");
    return k + p.x + p.y + match n { Some(r) => *r, None => 100 }
        + match s { Some(b) => slice_len(b) as i32, None => 0 };
}",
        Value::Integer(119, IntTy::I32),
    );
    for body in [
        "let o = Some(&p.x); p.x = 9; let k = match o { Some(r) => *r, None => 0 };",
        "let o = Some(&p.x); let c = o; p.x = 9; let k = match c { Some(r) => *r, None => 0 };",
        "let o = Some(&p.x); let mut i = 0; while i < 3 { p.x = i; i = i + 1; } \
         let k = match o { Some(r) => *r, None => 0 };",
        "let o = Some(&p.x); let mut k = 0; match o { Some(r) => { p.x = 3; k = *r; }, None => {} };",
        "let e = Some(&mut p.x); let k = p.x; match e { Some(r) => { *r = 7; }, None => {} };",
    ] {
        rejects(
            &format!("type P = {{ x: i32, y: i32 }};\nfn main() {{ let mut p = P {{ x: 1, y: 2 }}; {body} }}"),
            Category::InvalidProgram,
            "E3006",
        );
    }
}

#[test]
fn other_stored_reference_forms_remain_outside_the_slice() {
    for source in [
        "class C { pub a: &i32 }",
        "class E { pub a: &mut i32 }",
        "type N = { a: &&i32 };",
        "type U = union { a: &i32, b: i32 };",
        "type Box<T> = { v: T };\nfn main() { let x = 1; let b = Box::<One> { v: One { a: &x } }; }",
        "fn f(p: &P) -> One { return One { a: &p.x }; }",
        "fn f(v: One) -> i32 { return *v.a; }",
        "fn main() { let x = 1; let mut v = One { a: &x }; }",
        "fn main() { let x = 1; let o = Some(One { a: &x }); }",
        "fn main() { let x = 1; let mut o = Some(&x); }",
        "fn f(p: &P) -> Option<&i32> { return Some(&p.x); }",
        "fn main() { let v = vec_new::<One>(); }",
    ] {
        rejects(
            &format!("{TYPES}\n{source}\nfn main2() {{}}"),
            Category::Unsupported,
            "E0002",
        );
    }
}

//! B4 / S2 shared slices of `Vec<T>` (spec v0.4.27 §3.3, L91): slices and
//! element views keep the vector's shared borrow until their last use,
//! bounds are checked before an address forms, and shared reads never move
//! or implicitly copy a non-Copy element.
mod common;

use cappu_bootstrap::{compile, native::BuildConfig, runtime::Config, Category, CheckedProgram};
use std::{path::PathBuf, process::Command};

const ITEMS: &str = "
type Item = { n: u32, w: u32 };
class Boxed { n: u32 }
type Zero = { unit: void };
fn items() -> Vec<Item> {
    let mut v = vec_new::<Item>();
    match vec_try_push(&mut v, Item { n: 1, w: 2 }) { Some(_) => { return v; }, None => {} };
    match vec_try_push(&mut v, Item { n: 3, w: 4 }) { Some(_) => { return v; }, None => {} };
    match vec_try_push(&mut v, Item { n: 5, w: 6 }) { Some(_) => { return v; }, None => {} };
    return v;
}
fn boxes() -> Vec<Boxed> {
    let mut v = vec_new::<Boxed>();
    match vec_try_push(&mut v, Boxed { n: 4 }) { Some(_) => { return v; }, None => {} };
    return v;
}
fn zeros(count: usize) -> Vec<Zero> {
    let mut v = vec_new::<Zero>();
    let mut i = 0usize;
    while i < count {
        match vec_try_push(&mut v, Zero { unit: () }) { Some(_) => { return v; }, None => {} };
        i = i + 1;
    }
    return v;
}
fn push(v: &mut Vec<Item>, n: u32) {
    match vec_try_push(v, Item { n: n, w: 1 }) { Some(_) => {}, None => {} };
}
";

fn program(main: &str) -> String {
    format!("{ITEMS}{main}")
}

fn artifact(source: &str, name: &str) -> (CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let path = common::directory(name).join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let out = program
        .build_native("slices.cappu", &path, &BuildConfig::default())
        .unwrap();
    (program, out.executable)
}

/// The interpreter and an actual native binary must return the same value.
fn parity(source: &str, name: &str) -> String {
    let (program, binary) = artifact(source, name);
    let expected = program.run("main", Config::default()).unwrap().to_json();
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(String::from_utf8(native.stdout).unwrap().trim(), expected);
    expected
}

/// Both implementations trap with E4006 at the same source position, before
/// any out-of-range address or descriptor is formed.
fn bounds_trap(source: &str, message: &str) {
    let (program, binary) = artifact(source, "shared slices trap");
    let interpreted = program.run("main", Config::default()).unwrap_err();
    assert_eq!(interpreted.code, "E4006", "{interpreted:?}");
    let native = Command::new(&binary).output().unwrap();
    assert_eq!(native.status.code(), Some(3), "{native:?}");
    let error = String::from_utf8_lossy(&native.stderr);
    assert!(
        error.contains(&format!(
            ":{}:{}: error[E4006]: {message}",
            interpreted.span.line, interpreted.span.column
        )),
        "{error}"
    );
}

fn rejects(source: &str, category: Category, code: &str) -> String {
    let Err(error) = compile(source) else {
        panic!("accepted a rejected program");
    };
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
    error.message
}

#[test]
fn slices_sub_slices_and_element_views_read_in_place() {
    let result = parity(
        &program(
            "fn total(s: &[Item]) -> u32 {
    let mut i = 0usize;
    let mut sum = 0u32;
    while i < slice_len(s) {
        let r = slice_get(s, i);
        sum = sum + r.n * r.w;
        i = i + 1;
    }
    return sum;
}
fn count<T: allow drop>(s: &[T]) -> usize { return slice_len(s); }
fn read(b: &Boxed) -> u32 { return b.n; }
fn main() -> u32 {
    let mut v = items();
    let s = vec_as_slice(&v);
    let tail = slice_subslice(s, 1, 3);
    let inner = slice_subslice(tail, 1, 2);
    let first = slice_get(s, 0);
    let a = total(s);
    let b = total(tail);
    let c = (*first).n + slice_get(inner, 0).n;
    let d = count(inner) as u32;
    push(&mut v, 7);
    let boxed = boxes();
    let e = read(slice_get(vec_as_slice(&boxed), 0));
    return a * 100000 + b * 1000 + c * 10 + d + e + (vec_len(&v) as u32) * 10000000;
}",
        ),
        "shared slices read",
    );
    // a = 44, b = 42, c = 6, d = 1, e = 4, len = 4.
    assert!(result.contains("\"value\":44442065"), "{result}");
}

/// L91 ①②: an element view outlives its descriptor and keeps the vector
/// borrowed; after its last use the vector may change and be borrowed again.
#[test]
fn element_views_lock_the_vector_until_their_last_use() {
    let result = parity(
        &program(
            "fn main() -> u32 {
    let mut v = items();
    let r = slice_get(vec_as_slice(&v), 1);
    let k = r.n;
    push(&mut v, 9);
    let again = vec_as_slice(&v);
    return k * 100 + slice_get(again, 3).n * 10 + (slice_len(again) as u32);
}",
        ),
        "shared slices reborrow",
    );
    assert!(result.contains("\"value\":394"), "{result}");
    for body in [
        // A derived element view is still read after the push.
        "let mut v = items(); let r = slice_get(vec_as_slice(&v), 1); push(&mut v, 3); return r.n;",
        // A sub-slice keeps the borrow just like its parent.
        "let mut v = items(); let s = slice_subslice(vec_as_slice(&v), 0, 1);
         match vec_pop(&mut v) { Some(_) => {}, None => {} }; return slice_len(s) as u32;",
        "let mut v = items(); let r = slice_get(vec_as_slice(&v), 0);
         vec_set_copy(&mut v, 0, Item { n: 9, w: 9 }); return r.n;",
        // A nested sub-slice inherits the same borrow.
        "let mut v = items(); let s = slice_subslice(slice_subslice(vec_as_slice(&v), 0, 2), 1, 1);
         push(&mut v, 3); return slice_len(s) as u32;",
        // Moving the vector while a slice is live.
        "let v = items(); let s = vec_as_slice(&v); let w = v; return slice_len(s) as u32;",
        // A view used on the next iteration stays live across the back edge.
        "let mut v = items(); let r = slice_get(vec_as_slice(&v), 0); let mut i = 0u32;
         while i < 2 { i = i + r.n; push(&mut v, 3); } return i;",
        // Copies of a slice or view keep the same borrow.
        "let mut v = items(); let s = vec_as_slice(&v); let t = s; push(&mut v, 3); return slice_len(t) as u32;",
        "let mut v = items(); let r = slice_get(vec_as_slice(&v), 0); let q = r; push(&mut v, 3); return q.n;",
        // A field borrow derived from a view keeps it too.
        "let mut v = items(); let r = slice_get(vec_as_slice(&v), 0); let n = &r.n; push(&mut v, 3); return *n;",
        // Reassigning the vector would destroy the borrowed elements.
        "let mut v = items(); let s = vec_as_slice(&v); v = items(); return slice_len(s) as u32;",
    ] {
        rejects(
            &program(&format!("fn main() -> u32 {{ {body} }}")),
            Category::InvalidProgram,
            "E3006",
        );
    }
    // A slice made from an exclusive parameter blocks that parameter too.
    rejects(
        &program(
            "fn f(v: &mut Vec<Item>) -> u32 {
    let r = slice_get(vec_as_slice(v), 0);
    push(v, 3);
    return r.n;
}
fn main() -> u32 { let mut v = items(); return f(&mut v); }",
        ),
        Category::InvalidProgram,
        "E3006",
    );
}

/// L91 ③④: indices and ranges are checked before an address forms.
#[test]
fn out_of_range_access_traps_in_both_backends() {
    for (body, message) in [
        (
            "let v = items(); let s = vec_as_slice(&v); let i = slice_len(s); return slice_get(s, i).n;",
            "slice index out of bounds",
        ),
        (
            "let v = items(); let s = slice_subslice(vec_as_slice(&v), 2, 4); return slice_len(s) as u32;",
            "slice range out of bounds",
        ),
        (
            "let v = items(); let s = slice_subslice(vec_as_slice(&v), 2, 1); return slice_len(s) as u32;",
            "slice range out of bounds",
        ),
        (
            "let v = items(); let s = slice_subslice(vec_as_slice(&v), 1, 2); return slice_get(s, 1).n;",
            "slice index out of bounds",
        ),
        // L91 ⑦: zero-storage elements keep logical indices and bounds.
        (
            "let v = zeros(1); let s = slice_subslice(vec_as_slice(&v), 1, 2); return slice_len(s) as u32;",
            "slice range out of bounds",
        ),
    ] {
        bounds_trap(&program(&format!("fn main() -> u32 {{ {body} }}")), message);
    }
    // An empty vector that never allocated: the empty range is valid (C11
    // must not offset its null data pointer), and any index traps.
    let unallocated = parity(
        &program(
            "fn main() -> u32 {
    let v = vec_new::<Item>();
    let s = slice_subslice(vec_as_slice(&v), 0, 0);
    return (slice_len(s) as u32) + 7;
}",
        ),
        "shared slices unallocated",
    );
    assert!(unallocated.contains("\"value\":7"), "{unallocated}");
    bounds_trap(
        &program("fn main() -> u32 { let v = vec_new::<Item>(); return slice_get(vec_as_slice(&v), 0).n; }"),
        "slice index out of bounds",
    );
    // Empty ranges are valid at either end, including after the last index.
    let empty = parity(
        &program(
            "fn main() -> u32 {
    let v = items();
    let s = vec_as_slice(&v);
    let a = slice_subslice(s, 0, 0);
    let b = slice_subslice(s, 3, 3);
    let c = slice_subslice(slice_subslice(s, 1, 3), 2, 2);
    return (slice_len(a) + slice_len(b) + slice_len(c)) as u32 + 5;
}",
        ),
        "shared slices empty",
    );
    assert!(empty.contains("\"value\":5"), "{empty}");
    let result = parity(
        &program(
            "fn main() -> u32 {
    let v = zeros(3);
    let s = slice_subslice(vec_as_slice(&v), 1, 3);
    return slice_len(s) as u32;
}",
        ),
        "shared slices zero storage",
    );
    assert!(result.contains("\"value\":2"), "{result}");
}

/// L91 ⑤ and the Stage 0 boundaries of this first unit.
#[test]
fn shared_views_never_move_and_deferred_forms_are_reported() {
    let message = rejects(
        &program("fn main() -> u32 { let v = boxes(); let r = slice_get(vec_as_slice(&v), 0); let b = *r; return 0; }"),
        Category::InvalidProgram,
        "E3005",
    );
    assert!(message.contains("shared reference"), "{message}");
    rejects(
        &program("fn main() -> u32 { let v = items(); let r = slice_get(vec_as_slice(&v), 0); r.n = 5; return 0; }"),
        Category::InvalidProgram,
        "E2007",
    );
    for (source, fragment) in [
        (
            "fn main() -> u32 { let v = zeros(1); let r = slice_get(vec_as_slice(&v), 0); return 0; }",
            "zero-storage element",
        ),
        ("type Holder = { s: &[Item] }; fn main() -> u32 { return 0; }", "stored references"),
        (
            "fn make(v: &Vec<Item>) -> &[Item] { return vec_as_slice(v); } fn main() -> u32 { return 0; }",
            "explicit ensures borrows source",
        ),
        (
            "fn main() -> u32 { let v = items(); let mut s = vec_as_slice(&v); return 0; }",
            "reassignable reference storage",
        ),
        // `&[T]` checks its element where written, like `Vec<T>`.
        (
            "fn count<T>(s: &[T]) -> usize { return slice_len(s); } fn main() -> u32 { return 0; }",
            "complete allow drop type",
        ),
        // Brackets form only `&[T]`; indexing and arrays stay unsupported.
        (
            "fn main() -> u32 { let v = items(); return v[0].n; }",
            "not implemented",
        ),
        ("fn f(a: [u32; 4]) {} fn main() -> u32 { return 0; }", "not implemented"),
    ] {
        let message = rejects(&program(source), Category::Unsupported, "E0002");
        assert!(message.contains(fragment), "{source}: {message}");
    }
    // A shared slice never becomes an exclusive one (D057).
    rejects(
        &program("fn main() -> u32 { let v = items(); let s: &mut [Item] = vec_as_slice(&v); return 0; }"),
        Category::InvalidProgram,
        "E2001",
    );
    rejects(
        &program("fn main() -> u32 { let v = items(); return slice_len(&v) as u32; }"),
        Category::InvalidProgram,
        "E2001",
    );
}

/// F0's use case from #20: read tagged nodes in place through element views
/// with a borrowed match, without moving them out of the vector.
#[test]
fn borrowed_match_reads_tagged_elements_in_place() {
    let source = "
type Payload<T> = union { none: void, some: T };
class Opt<T> {
    priv tag: u8,
    priv payload: Payload<T>,
    invariant((self.tag == 0 && active(self.payload.none))
        || (self.tag == 1 && active(self.payload.some)))
    pub match { None: none, Some: some }
}
class Node { n: u32 }
fn some<T>(value: T) -> Opt<T> ensures case Some
    ensures ownership { return.payload.some <- value; }
{
    return Opt::<T> { tag: 1, payload: Payload::<T> { some: value } };
}
fn none<T>() -> Opt<T> ensures case None {
    return Opt::<T> { tag: 0, payload: Payload::<T> { none: () } };
}
fn main() -> u32 {
    let mut v = vec_new::<Opt<Node>>();
    match vec_try_push(&mut v, some::<Node>(Node { n: 7 })) { Some(_) => { return 0; }, None => {} };
    match vec_try_push(&mut v, none::<Node>()) { Some(_) => { return 0; }, None => {} };
    let s = vec_as_slice(&v);
    let mut total = 0u32;
    let mut i = 0usize;
    while i < slice_len(s) {
        let r = slice_get(s, i);
        match &*r { Some(node) => { total = total + node.n; }, None => { total = total + 100; } };
        i = i + 1;
    }
    return total * 10 + (vec_len(&v) as u32);
}";
    let result = parity(source, "shared slices match");
    assert!(result.contains("\"value\":1072"), "{result}");
}

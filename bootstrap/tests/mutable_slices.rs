//! B4 / D057 exclusive slices of `Vec<T>` (spec v0.4.32 §3.3, L96): every
//! use of an `&mut [T]` reborrows it, results of `slice_get_mut` and
//! `slice_subslice_mut` freeze the parent descriptor and the vector until
//! their last use, and bounds are checked before an address forms or an
//! element moves.
mod common;

use cappu_bootstrap::{compile, native::BuildConfig, runtime::Config, Category, CheckedProgram};
use std::{path::PathBuf, process::Command};

const ITEMS: &str = "
type Item = { n: u32, w: u32 };
type Bag = { items: Vec<u32> };
type Zero = { unit: void };
fn push(v: &mut Vec<u32>, x: u32) {
    match vec_try_push(v, x) { Some(_) => {}, None => {} };
}
fn pair() -> Vec<u32> {
    let mut v = vec_new::<u32>();
    push(&mut v, 1);
    push(&mut v, 2);
    return v;
}
fn items() -> Vec<Item> {
    let mut v = vec_new::<Item>();
    match vec_try_push(&mut v, Item { n: 1, w: 0 }) { Some(_) => { return v; }, None => {} };
    match vec_try_push(&mut v, Item { n: 2, w: 0 }) { Some(_) => { return v; }, None => {} };
    match vec_try_push(&mut v, Item { n: 3, w: 0 }) { Some(_) => { return v; }, None => {} };
    return v;
}
fn zeros() -> Vec<Zero> {
    let mut v = vec_new::<Zero>();
    match vec_try_push(&mut v, Zero { unit: () }) { Some(_) => { return v; }, None => {} };
    match vec_try_push(&mut v, Zero { unit: () }) { Some(_) => { return v; }, None => {} };
    return v;
}
fn at() -> usize { return 2; }
fn past() -> usize { return 3; }
";

fn program(main: &str) -> String {
    format!("{ITEMS}{main}")
}

fn artifact(source: &str, name: &str) -> (CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let path = common::directory(name).join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let out = program
        .build_native("mutable_slices.cappu", &path, &BuildConfig::default())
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

/// Both implementations trap with E4006 at the same source position.
fn bounds_trap(source: &str, message: &str) {
    let (program, binary) = artifact(source, "mutable slices trap");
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
        panic!("accepted a rejected program: {source}");
    };
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
    error.message
}

/// L96 ①⑦: writes through element references and sub-slices land in place,
/// the parent is usable again after the last use, and swaps move whole
/// elements; generic helpers and `&[T]` parameters take reborrows.
#[test]
fn element_references_sub_slices_and_swaps_write_in_place() {
    let result = parity(
        &program(
            "fn bump(s: &mut [Item], i: usize) { let r = slice_get_mut(s, i); r.n = r.n + 10; }
fn total(s: &[Item]) -> u32 {
    let mut i = 0usize;
    let mut sum = 0u32;
    while i < slice_len(s) { sum = sum + slice_get(s, i).n; i = i + 1; }
    return sum;
}
fn sort(s: &mut [u32]) {
    let mut i = 1usize;
    while i < slice_len(s) {
        let mut j = i;
        while j > 0 && *slice_get(s, j - 1) > *slice_get(s, j) {
            slice_swap(s, j - 1, j);
            j = j - 1;
        }
        i = i + 1;
    }
}
fn reverse<T: allow drop>(s: &mut [T]) {
    let n = slice_len(s);
    let mut i = 0usize;
    while i < n / 2 { slice_swap(s, i, n - 1 - i); i = i + 1; }
}
fn main() -> u32 {
    let mut v = items();
    let s = vec_as_mut_slice(&mut v);
    bump(s, 0);
    let r = slice_get_mut(s, 2);
    *r = Item { n: 100, w: 1 };
    let t = slice_subslice_mut(s, 1, 3);
    slice_swap(t, 0, 1);
    let x = slice_get_mut(t, 1);
    x.n = x.n + 1;
    let a = total(s);
    let mut w = vec_new::<u32>();
    push(&mut w, 5);
    push(&mut w, 2);
    push(&mut w, 9);
    push(&mut w, 1);
    sort(vec_as_mut_slice(&mut w));
    slice_swap(vec_as_mut_slice(&mut w), 2, 2);
    reverse(vec_as_mut_slice(&mut w));
    let b = vec_get_copy(&w, 0) * 1000 + vec_get_copy(&w, 3);
    let mut bags = vec_new::<Bag>();
    match vec_try_push(&mut bags, Bag { items: vec_new::<u32>() }) { Some(_) => {}, None => {} };
    let bag = slice_get_mut(vec_as_mut_slice(&mut bags), 0);
    push(&mut bag.items, 4);
    push(&mut bag.items, 6);
    let first = slice_get(vec_as_slice(&bags), 0);
    return a * 1000000 + b * 10 + (vec_len(&first.items) as u32);
}",
        ),
        "mutable slices write",
    );
    // v = [11, 100, 3] after the swap and bump, so a = 114; w = [9, 5, 2, 1],
    // so b = 9001; the bag holds two items.
    assert!(result.contains("\"value\":114090012"), "{result}");
}

/// L96 ②③⑥: a live derived reference freezes the parent descriptor and the
/// vector, two element references never coexist, and a shared reborrow
/// freezes writes; each control ends the reference before the next access.
#[test]
fn derived_references_freeze_their_parent_until_their_last_use() {
    for (index, source) in [
        "let s = vec_as_mut_slice(&mut v); let r = slice_get_mut(s, 0); let n = slice_len(s); *r = 5; return n as u32;",
        "let s = vec_as_mut_slice(&mut v); let r = slice_get_mut(s, 0); let n = vec_len(&v); *r = 5; return n as u32;",
        "let s = vec_as_mut_slice(&mut v); let a = slice_get_mut(s, 0); let b = slice_get_mut(s, 1); *a = 3; *b = 4; return 0;",
        "let r = slice_get_mut(vec_as_mut_slice(&mut v), 1); *r = 7; push(&mut v, 3); *r = 8; return 0;",
        "let s = vec_as_mut_slice(&mut v); let e = slice_get(s, 0); slice_swap(s, 0, 1); return *e;",
        "let s = vec_as_mut_slice(&mut v); let t = slice_as_slice(s); let r = slice_get_mut(s, 0); *r = 9; return *slice_get(t, 0);",
        "let s = vec_as_mut_slice(&mut v); let n = vec_len(&v); slice_swap(s, 0, 1); return n as u32;",
        "let s = vec_as_mut_slice(&mut v); let t = slice_subslice_mut(s, 0, 2); slice_swap(s, 0, 1); slice_swap(t, 0, 1); return 0;",
        "let s = vec_as_mut_slice(&mut v); let t = s; slice_swap(s, 0, 1); slice_swap(t, 0, 1); return 0;",
        "let s = vec_as_mut_slice(&mut v); both(s, s); return 0;",
        "let s = vec_as_mut_slice(&mut v); mixed(s, s); return 0;",
    ]
    .into_iter()
    .enumerate()
    {
        let message = rejects(
            &program(&format!("fn both(a: &mut [u32], b: &mut [u32]) {{}} fn mixed(a: &mut [u32], b: &[u32]) {{}} fn main() -> u32 {{ let mut v = pair(); {source} }}")),
            Category::InvalidProgram,
            "E3006",
        );
        assert!(message.contains("conflicts"), "{index}: {message}");
    }
    let result = parity(
        &program(
            "fn main() -> u32 {
    let mut v = pair();
    let s = vec_as_mut_slice(&mut v);
    let a = slice_get_mut(s, 0);
    *a = 3;
    let b = slice_get_mut(s, 1);
    *b = 4;
    let t = slice_as_slice(s);
    let seen = *slice_get(t, 1);
    let e = *slice_get(s, 0);
    slice_swap(s, 0, 1);
    let alias = s;
    slice_swap(alias, 0, 1);
    slice_swap(s, 0, 1);
    let r = slice_get_mut(vec_as_mut_slice(&mut v), 1);
    *r = *r + 10;
    push(&mut v, 5);
    return seen * 100000 + e * 10000 + vec_get_copy(&v, 0) * 1000 + vec_get_copy(&v, 1) * 10 + vec_get_copy(&v, 2);
}",
        ),
        "mutable slices relock",
    );
    // seen = 4, e = 3; after three swaps v = [4, 3], then v[1] += 10, push 5.
    assert!(result.contains("\"value\":434135"), "{result}");
}

/// L96 ④⑧: bounds are checked before an address forms or an element moves;
/// a swap of an index with itself changes nothing, and zero-storage
/// elements keep their logical indices.
#[test]
fn out_of_range_access_traps_before_any_move() {
    bounds_trap(
        &program("fn main() -> u32 { let mut v = pair(); let s = vec_as_mut_slice(&mut v); let r = slice_get_mut(s, at()); *r = 1; return 0; }"),
        "slice index out of bounds",
    );
    bounds_trap(
        &program("fn main() -> u32 { let mut v = pair(); let s = vec_as_mut_slice(&mut v); let t = slice_subslice_mut(s, 1, past()); return 0; }"),
        "slice range out of bounds",
    );
    bounds_trap(
        &program("fn main() -> u32 { let mut v = pair(); slice_swap(vec_as_mut_slice(&mut v), 0, at()); return vec_get_copy(&v, 0); }"),
        "slice index out of bounds",
    );
    bounds_trap(
        &program("fn main() -> u32 { let mut v = zeros(); slice_swap(vec_as_mut_slice(&mut v), 0, 1); slice_swap(vec_as_mut_slice(&mut v), at(), 0); return 0; }"),
        "slice index out of bounds",
    );
    let result = parity(
        &program("fn main() -> u32 { let mut v = pair(); slice_swap(vec_as_mut_slice(&mut v), 1, 1); return vec_get_copy(&v, 0) * 10 + vec_get_copy(&v, 1); }"),
        "mutable slices self swap",
    );
    assert!(result.contains("\"value\":12"), "{result}");
}

/// A region-backed vector's exclusive slices and element references lease
/// its arena like shared views (D056 unit 2b); after their last use the
/// arena may be reset.
#[test]
fn exclusive_views_of_region_vectors_lease_the_arena() {
    for source in [
        "let r = slice_get_mut(vec_as_mut_slice(&mut v), 0); let b = arena_reset(a); *r = 1; return 0;",
        "let s = vec_as_mut_slice(&mut v); let b = a; slice_swap(s, 0, 0); return 0;",
        "return take(vec_as_mut_slice(&mut v), a);",
    ] {
        let message = rejects(
            &format!("fn take<@r>(s: &mut [u32], a: Arena<@r>) -> u32 {{ return 1; }} fn main() -> u32 {{ let a = arena_new(); let mut v = vec_new_in::<u32>(arena_handle(&a)); match vec_try_push(&mut v, 4) {{ Some(_) => {{}}, None => {{}} }}; {source} }}"),
            Category::InvalidProgram,
            "E3006",
        );
        assert!(message.contains("a live borrow of 'v'"), "{message}");
    }
    let result = parity(
        "fn main() -> u32 {
    let a = arena_new();
    let mut v = vec_new_in::<u32>(arena_handle(&a));
    match vec_try_push(&mut v, 4) { Some(_) => {}, None => {} };
    let r = slice_get_mut(vec_as_mut_slice(&mut v), 0);
    *r = 6;
    let x = vec_get_copy(&v, 0);
    let b = arena_reset(a);
    return x;
}",
        "mutable slices arena",
    );
    assert!(result.contains("\"value\":6"), "{result}");
}

#[test]
fn misuse_and_deferred_forms_are_reported() {
    for (source, code, fragment) in [
        (
            "fn main() -> u32 { let v = pair(); let r = slice_get_mut(vec_as_slice(&v), 0); return 0; }",
            "E2001",
            "exclusive slice",
        ),
        (
            "fn main() -> u32 { let v = pair(); let s = vec_as_mut_slice(&v); return 0; }",
            "E2007",
            "exclusive reference",
        ),
        (
            "fn main() -> u32 { let mut v = pair(); let s = vec_as_mut_slice(&mut v); let e = slice_get(s, 0); *e = 3; return 0; }",
            "E2007",
            "exclusive reference",
        ),
        (
            "fn main() -> u32 { let mut v = pair(); let s: &[u32] = vec_as_mut_slice(&mut v); return 0; }",
            "E2001",
            "found &mut [u32]",
        ),
    ] {
        let message = rejects(&program(source), Category::InvalidProgram, code);
        assert!(message.contains(fragment), "{source}: {message}");
    }
    for (source, fragment) in [
        (
            "fn make(v: &mut Vec<u32>) -> &mut [u32] { return vec_as_mut_slice(v); } fn main() -> u32 { return 0; }",
            "aggregate reference results",
        ),
        (
            "fn main() -> u32 { let mut v = pair(); let mut s = vec_as_mut_slice(&mut v); return 0; }",
            "reassignable reference storage",
        ),
        (
            "fn main() -> u32 { let mut v = zeros(); let r = slice_get_mut(vec_as_mut_slice(&mut v), 0); return 0; }",
            "zero-storage element",
        ),
        (
            "class Holder { pub s: &mut [u32] } fn main() -> u32 { return 0; }",
            "stored references",
        ),
    ] {
        let message = rejects(&program(source), Category::Unsupported, "E0002");
        assert!(message.contains(fragment), "{source}: {message}");
    }
}

/// A non-Copy element is a fixed-element-type place (L21): an `&mut T`
/// parameter updates it in place, `replace` hands back the old element whole,
/// and generic helpers take `&mut [T]` of any element type.
#[test]
fn non_copy_elements_are_updated_and_exchanged_in_place() {
    let result = parity(
        &program(
            "fn add(b: &mut Bag) { push(&mut b.items, 7); }
fn flip<T>(s: &mut [T]) { let n = slice_len(s); slice_swap(s, 0, n - 1); }
fn main() -> u32 {
    let mut v = vec_new::<Bag>();
    match vec_try_push(&mut v, Bag { items: pair() }) { Some(_) => {}, None => {} };
    match vec_try_push(&mut v, Bag { items: vec_new::<u32>() }) { Some(_) => {}, None => {} };
    let s = vec_as_mut_slice(&mut v);
    add(slice_get_mut(s, 0));
    flip(s);
    // [Bag [], Bag [1, 2, 7]]: the old element comes back whole.
    let old = replace(slice_get_mut(s, 1), Bag { items: pair() });
    let kept = slice_get(vec_as_slice(&v), 0);
    return (vec_len(&old.items) * 10 + vec_len(&kept.items)) as u32;
}",
        ),
        "mutable slices non-copy",
    );
    assert!(result.contains("\"value\":30"), "{result}");
}

/// Shared operations take a shared reborrow of any `&mut [T]` expression,
/// not just a bound local; the result keeps the exclusive parent frozen
/// while it lives. Type annotations still do not convert implicitly.
#[test]
fn fresh_mutable_slices_feed_shared_operations() {
    let result = parity(
        &program(
            "fn main() -> u32 {
    let mut v = pair();
    let n = slice_len(vec_as_mut_slice(&mut v)) as u32;
    let e = *slice_get(vec_as_mut_slice(&mut v), 1);
    let t = slice_as_slice(vec_as_mut_slice(&mut v));
    let m = slice_len(t) as u32;
    let s = vec_as_mut_slice(&mut v);
    let u = slice_subslice(slice_subslice_mut(s, 0, 2), 1, 2);
    let x = *slice_get(u, 0);
    slice_swap(s, 0, 1);
    push(&mut v, 3);
    return n * 10000 + e * 1000 + m * 100 + x * 10 + vec_get_copy(&v, 0);
}",
        ),
        "mutable slices shared operands",
    );
    assert!(result.contains("\"value\":22222"), "{result}");
    for source in [
        "let s = vec_as_mut_slice(&mut v); let e = slice_get(slice_subslice_mut(s, 0, 2), 0); slice_swap(s, 0, 1); return *e;",
        "let t = slice_as_slice(vec_as_mut_slice(&mut v)); push(&mut v, 3); return slice_len(t) as u32;",
        "let t = slice_as_slice(vec_as_mut_slice(&mut v)); let n = vec_len(&v); return (slice_len(t) + n) as u32;",
    ] {
        let message = rejects(
            &program(&format!("fn main() -> u32 {{ let mut v = pair(); {source} }}")),
            Category::InvalidProgram,
            "E3006",
        );
        assert!(message.contains("conflicts"), "{source}: {message}");
    }
}

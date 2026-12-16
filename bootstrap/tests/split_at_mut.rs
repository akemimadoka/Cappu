//! `slice_split_at_mut` (D077, v0.4.36 / L100): two exclusive halves of
//! one `&mut [T]` that never overlap each other, freeze the operand and its
//! vector until both end, and may be returned or forwarded only as the two
//! halves of one split.
mod common;
use cappu_bootstrap::{compile, native::BuildConfig, runtime::Config, Category, CheckedProgram};
use std::{path::PathBuf, process::Command};

const HEADER: &str = "type Halves<T> = { left: &mut [T], right: &mut [T] };
type Two = { a: &mut [u32], b: &mut [u32] };
type Three = { a: &mut [u32], b: &mut [u32], c: &mut [u32] };
type Mixed = { a: &mut [u32], b: &[u32] };
type Zero = { unit: void };
fn push(v: &mut Vec<u32>, x: u32) { match vec_try_push(v, x) { Some(_) => {}, None => {} }; }
fn halves<T>(s: &mut [T], mid: usize) -> Halves<T>
ensures borrows { return.left <- s; return.right <- s; } {
    return slice_split_at_mut(s, mid);
}
fn outer(s: &mut [u32]) -> Two ensures borrows { return.a <- s; return.b <- s; } {
    let h = halves(s, 2);
    let l = slice_split_at_mut(h.left, 1);
    return Two { a: l.right, b: h.right };
}
fn five() -> Vec<u32> {
    let mut v = vec_new::<u32>();
    push(&mut v, 1); push(&mut v, 2); push(&mut v, 3); push(&mut v, 4); push(&mut v, 5);
    return v;
}";

fn artifact(source: &str, name: &str) -> (CheckedProgram, PathBuf) {
    let program = compile(&format!("{HEADER}\n{source}")).unwrap();
    let path = common::directory(name).join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let out = program
        .build_native("split_at_mut.cappu", &path, &BuildConfig::default())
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

#[track_caller]
fn rejects(source: &str, category: Category, code: &str) {
    let error = compile(&format!("{HEADER}\n{source}")).unwrap_err();
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
}

#[test]
fn halves_are_used_separately_and_forwarded_through_summaries() {
    let result = parity(
        "fn main() -> u32 {
    let mut v = five();
    let h = slice_split_at_mut(vec_as_mut_slice(&mut v), 2);
    let l = h.left;
    let r = h.right;
    slice_swap(l, 0, 1);
    slice_swap(r, 0, 2);
    slice_swap(l, 0, 1);
    slice_swap(r, 1, 2);
    let g = halves(vec_as_mut_slice(&mut v), 3);
    slice_swap(g.right, 0, 1);
    let t = outer(vec_as_mut_slice(&mut v));
    let n = (slice_len(t.a) as u32) * 10 + (slice_len(t.b) as u32);
    return n * 100000 + vec_get_copy(&v, 0) * 10000 + vec_get_copy(&v, 2) * 100
        + vec_get_copy(&v, 4);
}",
        "split halves",
    );
    // v = [1, 2, 5, 4, 3]; outer returns halves of length 1 and 3.
    assert!(result.contains("\"value\":1310503"), "{result}");
    // Empty and zero-storage operands split without advancing a pointer.
    let result = parity(
        "fn main() -> usize {
    let mut e = vec_new::<u32>();
    let h = slice_split_at_mut(vec_as_mut_slice(&mut e), 0);
    let mut z = vec_new::<Zero>();
    match vec_try_push(&mut z, Zero { unit: () }) { Some(_) => { return 0; }, None => {} };
    match vec_try_push(&mut z, Zero { unit: () }) { Some(_) => { return 0; }, None => {} };
    let k = slice_split_at_mut(vec_as_mut_slice(&mut z), 1);
    let r = k.right;
    slice_swap(r, 0, 0);
    return slice_len(h.left) * 1000 + slice_len(h.right) * 100 + slice_len(k.left) * 10
        + slice_len(r);
}",
        "split edges",
    );
    assert!(result.contains("\"value\":11"), "{result}");
}

#[test]
fn split_points_past_the_end_trap_in_both_implementations() {
    let (program, binary) = artifact(
        "fn main() { let mut v = five(); let h = slice_split_at_mut(vec_as_mut_slice(&mut v), 6); }",
        "split trap",
    );
    let interpreted = program.run("main", Config::default()).unwrap_err();
    assert_eq!(interpreted.code, "E4006", "{interpreted:?}");
    let native = Command::new(&binary).output().unwrap();
    assert_eq!(native.status.code(), Some(3), "{native:?}");
    let error = String::from_utf8_lossy(&native.stderr);
    assert!(
        error.contains(&format!(
            ":{}:{}: error[E4006]: slice split point out of bounds",
            interpreted.span.line, interpreted.span.column
        )),
        "{error}"
    );
}

#[test]
fn halves_freeze_their_operand_and_vector() {
    for body in [
        // The vector stays frozen while a half lives.
        "let mut v = five(); let h = slice_split_at_mut(vec_as_mut_slice(&mut v), 1); \
         let l = h.left; push(&mut v, 2); slice_swap(l, 0, 0);",
        // So does the split operand.
        "let mut v = five(); let s = vec_as_mut_slice(&mut v); \
         let h = slice_split_at_mut(s, 1); let l = h.left; slice_swap(s, 0, 0); slice_swap(l, 0, 0);",
        // Halves returned through a summary keep the same lock.
        "let mut v = five(); let g = halves(vec_as_mut_slice(&mut v), 0); let r = g.right; \
         let k = vec_len(&v); slice_swap(r, 0, 0);",
        // A half is moved out of the record by its first use.
        "let mut v = five(); let h = slice_split_at_mut(vec_as_mut_slice(&mut v), 2); \
         slice_swap(h.left, 0, 1); slice_swap(h.left, 0, 1);",
    ] {
        let code = if body.contains("h.left, 0, 1); slice_swap(h.left") {
            "E3001"
        } else {
            "E3006"
        };
        rejects(&format!("fn main() {{ {body} }}"), Category::InvalidProgram, code);
    }
    // After the last use of both halves the vector is usable again.
    let result = parity(
        "fn main() -> usize {
    let mut v = five();
    let g = halves(vec_as_mut_slice(&mut v), 1);
    slice_swap(g.right, 0, 3);
    push(&mut v, 6);
    return vec_len(&v);
}",
        "split resume",
    );
    assert!(result.contains("\"value\":6"), "{result}");
}

#[test]
fn overlapping_leaves_must_be_the_two_halves_of_one_split() {
    for (function, code) in [
        // A half of another slice does not prove disjointness from s.
        ("fn f(s: &mut [u32], t: &mut [u32]) -> Two ensures borrows { return.a <- s; return.b <- s; } \
          { let h = slice_split_at_mut(s, 0); let k = slice_split_at_mut(t, 0); \
          return Two { a: h.left, b: k.right }; }", "E3010"),
        // First-version groups have exactly two halves.
        ("fn f(s: &mut [u32]) -> Three ensures borrows { return.a <- s; return.b <- s; return.c <- s; } \
          { let h = slice_split_at_mut(s, 0); let k = slice_split_at_mut(h.right, 0); \
          return Three { a: h.left, b: k.left, c: k.right }; }", "E2010"),
        // A shared leaf cannot overlap an exclusive one.
        ("fn f(s: &mut [u32]) -> Mixed ensures borrows { return.a <- s; return.b <- s; } \
          { let h = slice_split_at_mut(s, 0); return Mixed { a: h.left, b: h.right }; }", "E2010"),
        // Splitting needs an exclusive slice.
        ("fn f(s: &[u32]) -> u32 { let h = slice_split_at_mut(s, 0); return 1; }", "E2001"),
        // Splitting writes through the operand.
        ("fn f(s: &mut [u32], n: &mut u32) -> u32 writes(n) \
          { let h = slice_split_at_mut(s, 0); return 1; }", "E2019"),
    ] {
        rejects(function, Category::InvalidProgram, code);
    }
    // Halves of a further split of one half still count (D077 item 2).
    compile(&format!(
        "{HEADER}\nfn f(s: &mut [u32]) -> Two ensures borrows {{ return.a <- s; return.b <- s; }} \
         {{ let h = slice_split_at_mut(s, 0); let k = slice_split_at_mut(h.right, 0); \
         let l = slice_split_at_mut(h.left, 0); return Two {{ a: l.right, b: k.left }}; }}"
    ))
    .unwrap();
}

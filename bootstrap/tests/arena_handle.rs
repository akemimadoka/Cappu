//! D056 unit 2b / L95 ③⑤ acceptance: the `ArenaHandle<@r>` backing-storage
//! lease. `Vec<T, ArenaHandle<@r>>` allocates region chunks (4*usize ABI,
//! no-op dealloc, elements still destroyed in reverse order), the region frees
//! every chunk when reset or destroyed, and reset / destruction / move of the
//! arena is rejected while a handle-branded value is live or awaits cleanup.
mod common;

use std::{
    fs,
    path::PathBuf,
    process::{Command, Output},
};

fn cappu() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_cappu"))
}

/// A single source file: the `observe` host binding is not a project item.
fn project(source: &str, label: &str) -> PathBuf {
    let file = common::directory(label).join("main.cappu");
    fs::write(&file, source).unwrap();
    file
}

fn text(output: Output) -> (bool, String, String) {
    (
        output.status.success(),
        String::from_utf8(output.stdout).unwrap().trim().to_owned(),
        String::from_utf8(output.stderr)
            .unwrap()
            .replace("\r\n", "\n"),
    )
}

/// Run on the VM and as an actual C11 binary with `observe` bound; stdout,
/// observation events and the heap trace must match line for line.
fn parity(source: &str, label: &str, budget: Option<usize>) -> (String, String, String) {
    let manifest = project(source, label);
    let mut flags = vec!["--trace-heap".to_owned(), "yes".to_owned()];
    if let Some(budget) = budget {
        flags.extend(["--heap-budget".to_owned(), budget.to_string()]);
    }
    let vm = text(
        Command::new(cappu())
            .arg("run")
            .arg(&manifest)
            .args(["--bind", "observe=observe"])
            .args(&flags)
            .output()
            .unwrap(),
    );
    assert!(vm.0, "VM failed: {vm:?}");
    let exe = manifest
        .parent()
        .unwrap()
        .join(format!("app{}", std::env::consts::EXE_SUFFIX));
    let build = text(
        Command::new(cappu())
            .arg("build")
            .arg(&manifest)
            .args(["--bind", "observe=observe", "-o"])
            .arg(&exe)
            .output()
            .unwrap(),
    );
    assert!(build.0, "build failed: {build:?}");
    let native = text(Command::new(&exe).args(&flags).output().unwrap());
    assert_eq!(native, vm, "VM and C11 must match");
    let c = fs::read_to_string(exe.with_extension("c")).unwrap();
    (vm.1, vm.2, c)
}

fn rejects(source: &str, label: &str, code: &str, message: &str) {
    let manifest = project(source, label);
    let (ok, _, stderr) = text(
        Command::new(cappu())
            .arg("check")
            .arg(&manifest)
            .output()
            .unwrap(),
    );
    assert!(
        !ok && stderr.contains(&format!("error[{code}]")) && stderr.contains(message),
        "{label}: expected {code} '{message}', got: {stderr}"
    );
}

const NOTE: &str = r#"
extern fn observe(tag: usize);
class Note { tag: usize, drop(&mut self) { observe(self.tag); } }
fn touch<@r>(h: ArenaHandle<@r>) -> usize { return 1; }
fn take<@r>(a: Arena<@r>) -> usize { return 2; }
fn fill<@r>(v: &mut Vec<Note, ArenaHandle<@r>>, first: usize, end: usize) -> usize {
    let mut i = first;
    while i < end {
        match vec_try_push(v, Note { tag: i }) {
            Some(rejected) => { observe(100 + rejected.tag); return i - first; },
            None => {},
        };
        i = i + 1;
    }
    return end - first;
}
"#;

#[test]
fn region_vectors_grow_in_chunks_and_free_only_with_their_arena() {
    let source = format!(
        "{NOTE}
fn main() -> usize {{
    let a = arena_new();
    let h = arena_handle(&a);
    let mut total: usize = 0;
    {{
        let mut v = vec_new_in::<Note>(h);
        total = total + fill(&mut v, 1, 4);
        observe(50);
    }}
    observe(60);
    let b = arena_reset(a);
    observe(70);
    let mut w = vec_new_in::<u32>(arena_handle(&b));
    match vec_try_push(&mut w, 5) {{ Some(_) => {{ return 99; }}, None => {{}} }};
    let n = touch(arena_handle(&b));
    return total + vec_len(&w) + n;
}}
"
    );
    let (stdout, trace, c) = parity(&source, "arena_handle_parity", None);
    assert!(
        stdout.contains("\"value\":5"),
        "unexpected stdout: {stdout}"
    );
    // Three growth chunks; the vector's cleanup destroys its elements in
    // reverse order without releasing storage; reset frees the old region's
    // chunks newest first; the second region frees its chunk at exit.
    assert_eq!(
        trace,
        "heap[allocated:8:8]\nheap[allocated:16:8]\nheap[allocated:32:8]\n\
         observe[50]\nobserve[3]\nobserve[2]\nobserve[1]\nobserve[60]\n\
         heap[released]\nheap[released]\nheap[released]\nobserve[70]\n\
         heap[allocated:4:4]\nheap[released]\n"
    );
    let ptr = std::mem::size_of::<usize>();
    assert!(
        c.contains("typedef cp_arena_vector cp_t")
            && c.contains(&format!("== {} && _Alignof", 4 * ptr))
            && c.contains("Cappu arena vector layout mismatch"),
        "expected a 4*usize static assertion for Vec<T, ArenaHandle<@r>>"
    );
    assert!(
        c.contains("typedef cp_arena *cp_t") && c.contains("Cappu arena handle layout mismatch"),
        "expected a 1*usize static assertion for ArenaHandle<@r>"
    );
}

#[test]
fn region_growth_failure_keeps_the_vector_and_returns_the_element() {
    let source = format!(
        "{NOTE}
fn main() -> usize {{
    let a = arena_new();
    let mut v = vec_new_in::<Note>(arena_handle(&a));
    let pushed = fill(&mut v, 1, 6);
    return pushed * 10 + vec_len(&v);
}}
"
    );
    let (stdout, trace, _) = parity(&source, "arena_handle_budget", Some(2));
    assert!(
        stdout.contains("\"value\":22"),
        "unexpected stdout: {stdout}"
    );
    assert_eq!(
        trace,
        "heap[allocated:8:8]\nheap[allocated:16:8]\nheap[failed:32:8]\n\
         observe[103]\nobserve[3]\nobserve[2]\nobserve[1]\n\
         heap[released]\nheap[released]\n"
    );
}

#[test]
fn the_lease_rejects_reset_destruction_and_moves_of_a_leased_arena() {
    let cases: &[(&str, &str, &str, &str)] = &[
        (
            "move_live_handle",
            "fn main() -> usize { let a = arena_new(); let h = arena_handle(&a); let b = a; return touch(h); }",
            "E3006",
            "cannot move or reset 'a': 'h'",
        ),
        (
            "reset_pending_cleanup",
            "fn main() -> usize { let a = arena_new(); let v = vec_new_in::<Note>(arena_handle(&a)); let b = arena_reset(a); return 0; }",
            "E3006",
            "cannot move or reset 'a': 'v'",
        ),
        (
            "reset_live_vector",
            "fn main() -> usize { let a = arena_new(); let v = vec_new_in::<u32>(arena_handle(&a)); let b = arena_reset(a); return vec_len(&v); }",
            "E3006",
            "cannot move or reset 'a': 'v'",
        ),
        (
            "move_into_call",
            "fn main() -> usize { let a = arena_new(); let v = vec_new_in::<Note>(arena_handle(&a)); return take(a); }",
            "E3006",
            "cannot move or reset 'a': 'v'",
        ),
        (
            "move_in_branch",
            "fn f<@r>(h: ArenaHandle<@r>, a: Arena<@r>) -> usize { if true { let b = a; } return touch(h); }",
            "E3006",
            "cannot move or reset 'a': 'h'",
        ),
        (
            "destroy_before_vector",
            "fn f<@r>(v: Vec<Note, ArenaHandle<@r>>, a: Arena<@r>) -> usize { return 0; }",
            "E3006",
            "cannot destroy 'a': 'v'",
        ),
        (
            "return_region_vector",
            "fn f<@r>(h: ArenaHandle<@r>, a: Arena<@r>) -> Vec<u32, ArenaHandle<@r>> { let v = vec_new_in::<u32>(h); return v; }",
            "E3006",
            "returned value uses its backing storage",
        ),
        (
            "reset_live_slice",
            "fn main() -> u32 { let a = arena_new(); let mut v = vec_new_in::<u32>(arena_handle(&a)); match vec_try_push(&mut v, 42) { Some(_) => {}, None => {} }; let s = vec_as_slice(&v); let b = arena_reset(a); return *slice_get(s, 0); }",
            "E3006",
            "a live borrow of 'v'",
        ),
        (
            "reset_live_element",
            "fn main() -> u32 { let a = arena_new(); let mut v = vec_new_in::<u32>(arena_handle(&a)); match vec_try_push(&mut v, 42) { Some(_) => {}, None => {} }; let e = slice_get(vec_as_slice(&v), 0); let b = arena_reset(a); return *e; }",
            "E3006",
            "a live borrow of 'v'",
        ),
        (
            "same_call_handle",
            "fn f<@r>(h: ArenaHandle<@r>, a: Arena<@r>) -> usize { return 1; } fn main() -> usize { let a = arena_new(); let h = arena_handle(&a); return f(h, a); }",
            "E3006",
            "into a call that also passes",
        ),
        (
            "same_call_temporary_handle",
            "fn f<@r>(h: ArenaHandle<@r>, a: Arena<@r>) -> usize { return 1; } fn main() -> usize { let a = arena_new(); return f(arena_handle(&a), a); }",
            "E3006",
            "into a call that also passes",
        ),
        (
            "same_call_vector",
            "fn g<@r>(v: Vec<u32, ArenaHandle<@r>>, a: Arena<@r>) -> usize { return 1; } fn main() -> usize { let a = arena_new(); let v = vec_new_in::<u32>(arena_handle(&a)); return g(v, a); }",
            "E3006",
            "into a call that also passes",
        ),
        (
            "same_call_vector_reference",
            "fn g<@r>(v: &Vec<u32, ArenaHandle<@r>>, a: Arena<@r>) -> usize { return 1; } fn main() -> usize { let a = arena_new(); let v = vec_new_in::<u32>(arena_handle(&a)); return g(&v, a); }",
            "E3006",
            "into a call that also passes",
        ),
        (
            "same_call_slice",
            "fn k<@r>(s: &[u32], a: Arena<@r>) -> usize { return 1; } fn main() -> usize { let a = arena_new(); let v = vec_new_in::<u32>(arena_handle(&a)); return k(vec_as_slice(&v), a); }",
            "E3006",
            "a live borrow of 'v'",
        ),
        (
            "mixed_regions",
            "fn main() -> usize { let a = arena_new(); let b = arena_new(); let mut v = vec_new_in::<u32>(arena_handle(&a)); v = vec_new_in::<u32>(arena_handle(&b)); return 0; }",
            "E2018",
            "distinct region identities",
        ),
        (
            "handle_in_option",
            "fn main() -> usize { let a = arena_new(); let o = Some(arena_handle(&a)); return 0; }",
            "E2018",
            "would hide a region brand",
        ),
        (
            "branded_element",
            "fn f<@r>(h: ArenaHandle<@r>) -> usize { let v = vec_new_in::<ArenaHandle<@r>>(h); return 0; }",
            "E2018",
            "would hide a region brand",
        ),
        (
            "owned_in_region",
            "fn f<@r>(o: Owned<u32, ArenaHandle<@r>>) -> usize { return 0; }",
            "E0002",
            "Owned<T, ArenaHandle<@r>> is not implemented",
        ),
        (
            "region_byte_io",
            "fn main() -> u8 { let a = arena_new(); let v = vec_new_in::<u8>(arena_handle(&a)); return io_write_stdout(&v); }",
            "E0002",
            "byte I/O on a region-backed vector",
        ),
    ];
    for (label, body, code, message) in cases {
        rejects(
            &format!("{NOTE}\n{body}\n"),
            &format!("arena_handle_{label}"),
            code,
            message,
        );
    }
}

#[test]
fn the_lease_ends_with_the_last_use_and_pending_cleanup() {
    let source = format!(
        "{NOTE}
fn build<@r>(h: ArenaHandle<@r>) -> Vec<u32, ArenaHandle<@r>> {{
    let mut v = vec_new_in::<u32>(h);
    match vec_try_push(&mut v, 1) {{ Some(_) => {{}}, None => {{}} }};
    return v;
}}
fn main() -> usize {{
    let a = arena_new();
    let h = arena_handle(&a);
    let n = touch(h);
    let v = build(h);
    let m = vec_len(&v);
    let s = vec_as_slice(&v);
    let first = *slice_get(s, 0);
    // The handle, the Copy-element vector and its slice are dead: the
    // arena may move.
    let b = a;
    let mut w = vec_new_in::<Note>(arena_handle(&b));
    let k = fill(&mut w, 7, 8);
    return n + m + k + vec_len(&w) + (first as usize) - 1;
}}
"
    );
    let (stdout, trace, _) = parity(&source, "arena_handle_last_use", None);
    assert!(
        stdout.contains("\"value\":4"),
        "unexpected stdout: {stdout}"
    );
    // At exit w is destroyed before its arena, which then frees both chunks.
    assert_eq!(
        trace,
        "heap[allocated:4:4]\nheap[allocated:8:8]\nobserve[7]\nheap[released]\nheap[released]\n"
    );
}

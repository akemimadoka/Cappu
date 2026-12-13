//! `vec_set_copy`: checked, non-allocating replacement of a Copy element.
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{
        Config, HeapOptions,
        RuntimeEvent::{self, HeapAllocated, HeapReleased},
        Value,
    },
    CheckedProgram, IntTy,
};
use std::{path::PathBuf, process::Command};

fn artifact(source: &str) -> (CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let path = common::directory("vector set copy")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let out = program
        .build_native("vector.cappu", &path, &BuildConfig::default())
        .unwrap();
    (program, out.executable)
}

fn execute(path: &std::path::Path, budget: Option<usize>) -> std::process::Output {
    let mut command = Command::new(path);
    command.args(["--trace-heap", "yes"]);
    if let Some(value) = budget {
        command.args(["--heap-budget", &value.to_string()]);
    }
    command.output().unwrap()
}

/// The interpreter and the actual native binary must return the same value
/// and record exactly the expected allocation events.
fn compare(source: &str, budget: Option<usize>, expected: &[RuntimeEvent]) -> Value {
    let (program, binary) = artifact(source);
    let mut events = Vec::new();
    let vm = program
        .run_with_events(
            "main",
            Config::default(),
            HeapOptions {
                budget,
                trace: true,
            },
            &mut events,
        )
        .unwrap();
    assert_eq!(events, expected);
    let native = execute(&binary, budget);
    assert!(
        native.status.success(),
        "{}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(String::from_utf8_lossy(&native.stdout).trim(), vm.to_json());
    assert_eq!(
        String::from_utf8_lossy(&native.stderr)
            .lines()
            .collect::<Vec<_>>(),
        expected
            .iter()
            .map(RuntimeEvent::to_string)
            .collect::<Vec<_>>()
    );
    vm.value
}

/// Both implementations must trap with E4006 at the same source position.
fn bounds_trap(source: &str) {
    let (program, binary) = artifact(source);
    let interpreted = program.run("main", Config::default()).unwrap_err();
    assert_eq!(interpreted.code, "E4006");
    let native = execute(&binary, None);
    assert_eq!(native.status.code(), Some(3));
    let error = String::from_utf8_lossy(&native.stderr);
    assert!(
        error.contains(&format!(
            ":{}:{}: error[E4006]: vector index out of bounds",
            interpreted.span.line, interpreted.span.column
        )),
        "{error}"
    );
}

const UNION_FIND: &str = "
type Pair = { left: usize, right: usize };
fn find(parent: &Vec<usize>, start: usize) -> usize {
    let mut node = start;
    while vec_get_copy(parent, node) != node { node = vec_get_copy(parent, node); }
    return node;
}
fn join(parent: &mut Vec<usize>, a: usize, b: usize) {
    let ra = find(parent, a);
    let rb = find(parent, b);
    if ra != rb { vec_set_copy(parent, ra, rb); }
}
fn main() -> usize {
    let mut parent = vec_new::<usize>();
    let mut i: usize = 0;
    while i < 8 { let _ = vec_try_push(&mut parent, i); i = i + 1; }
    join(&mut parent, 0, 1);
    join(&mut parent, 2, 3);
    join(&mut parent, 1, 3);
    join(&mut parent, 5, 6);
    let mut roots: usize = 0;
    i = 0;
    while i < 8 { if find(&parent, i) == i { roots = roots + 1; } i = i + 1; }
    let mut pairs = vec_new::<Pair>();
    let _ = vec_try_push(&mut pairs, Pair { left: 1, right: 2 });
    vec_set_copy(&mut pairs, 0, Pair { left: 20, right: 22 });
    let pair = vec_get_copy(&pairs, 0);
    return roots * 1000 + vec_len(&parent) * 100 + pair.left + pair.right;
}
";

#[test]
fn indexed_writes_replace_elements_without_allocating() {
    // Only the pushes allocate; every write reuses the initialized prefix.
    let expected = [
        HeapAllocated { size: 8, align: 8 },
        HeapAllocated { size: 16, align: 8 },
        HeapReleased,
        HeapAllocated { size: 32, align: 8 },
        HeapReleased,
        HeapAllocated { size: 64, align: 8 },
        HeapReleased,
        HeapAllocated { size: 16, align: 8 },
        HeapReleased,
        HeapReleased,
    ];
    // Four sets, length eight, and the replaced pair 20 + 22.
    assert_eq!(
        compare(UNION_FIND, None, &expected),
        Value::Integer(4842, IntTy::Usize)
    );
    // A budget that covers exactly the pushes still suffices.
    assert_eq!(
        compare(UNION_FIND, Some(5), &expected),
        Value::Integer(4842, IntTy::Usize)
    );
}

#[test]
fn the_index_is_checked_before_any_element_access() {
    // Index equal to the length, on an empty vector, and after a pop.
    for source in [
        "fn main() { let mut v = vec_new::<u32>(); let _ = vec_try_push(&mut v, 1); vec_set_copy(&mut v, 1, 9); }",
        "fn main() { let mut v = vec_new::<u32>(); vec_set_copy(&mut v, 0, 9); }",
        "fn main() { let mut v = vec_new::<u32>(); let _ = vec_try_push(&mut v, 1); let _ = vec_pop(&mut v); vec_set_copy(&mut v, 0, 9); }",
        "fn main() { let mut v = vec_new::<void>(); let _ = vec_try_push(&mut v, ()); vec_set_copy(&mut v, 1, ()); }",
    ] {
        bounds_trap(source);
    }
}

#[test]
fn zero_sized_elements_are_written_without_backing_bytes() {
    let source = "
fn main() -> usize {
    let mut v = vec_new::<void>();
    let _ = vec_try_push(&mut v, ());
    let _ = vec_try_push(&mut v, ());
    vec_set_copy(&mut v, 1, ());
    vec_set_copy(&mut v, 0, ());
    return vec_len(&v);
}";
    assert_eq!(
        compare(source, Some(0), &[]),
        Value::Integer(2, IntTy::Usize)
    );
}

#[test]
fn static_preconditions_reject_shared_non_copy_and_aliased_writes() {
    for (source, code) in [
        // A shared vector reference cannot be written.
        ("fn main() { let v = vec_new::<u32>(); vec_set_copy(&v, 0, 1); }", "E2007"),
        ("fn write(v: &Vec<u32>) { vec_set_copy(v, 0, 1); } fn main() {}", "E2007"),
        // Only Copy elements can be replaced in place.
        ("class Item { n: u32 } fn main() { let mut v = vec_new::<Item>(); vec_set_copy(&mut v, 0, Item { n: 1 }); }", "E2013"),
        // The value must have the element type and the index must be usize.
        ("fn main() { let mut v = vec_new::<u32>(); vec_set_copy(&mut v, 0, true); }", "E2001"),
        ("fn main() { let mut v = vec_new::<u32>(); vec_set_copy(&mut v, true, 1); }", "E2001"),
        // The exclusive vector borrow excludes other access while it is live.
        ("fn main() { let mut v = vec_new::<u32>(); vec_set_copy(&mut v, 0, vec_get_copy(&v, 0)); }", "E3006"),
        ("fn main() { let mut v = vec_new::<u32>(); let view = &v; vec_set_copy(&mut v, 0, 1); let _ = vec_len(view); }", "E3006"),
        ("fn main() { let v = vec_new::<u32>(); vec_set_copy(&mut v, 0, 1); }", "E2007"),
    ] {
        let Err(error) = compile(source) else {
            panic!("accepted {source}");
        };
        assert_eq!(error.code, code, "{source}: {error:?}");
    }
    // Reading the value first, then writing, needs no overlapping borrow.
    let source = "
fn main() -> u32 {
    let mut v = vec_new::<u32>();
    let _ = vec_try_push(&mut v, 40);
    let _ = vec_try_push(&mut v, 2);
    let sum = vec_get_copy(&v, 0) + vec_get_copy(&v, 1);
    vec_set_copy(&mut v, 1, sum);
    return vec_get_copy(&v, 1);
}";
    let expected = [
        HeapAllocated { size: 4, align: 4 },
        HeapAllocated { size: 8, align: 4 },
        HeapReleased,
        HeapReleased,
    ];
    assert_eq!(
        compare(source, None, &expected),
        Value::Integer(42, IntTy::U32)
    );
}

//! D058 / L97 byte string literals (spec v0.4.33 §3.3, §4.1, L97):
//! `b"..."` is a static `&[u8]` constant with zero heap allocation, full
//! embedded-NUL preservation, `@static` provenance, Option (a) static-return
//! rules, and VM/C11 parity.
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HeapOptions},
    Category, CheckedProgram,
};
use std::{
    collections::BTreeMap,
    path::{Path, PathBuf},
    process::Command,
};

fn rejects(source: &str, category: Category, code: &str) -> String {
    let error = compile(source).unwrap_err();
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
    error.message
}

fn artifact(source: &str, name: &str) -> (CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let path = common::directory(name).join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let out = program
        .build_native("byte_strings.cappu", &path, &BuildConfig::default())
        .unwrap();
    (program, out.executable)
}

fn parity(source: &str, name: &str) -> String {
    let (program, binary) = artifact(source, name);
    let expected = program.run("main", Config::default()).unwrap().to_json();
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(String::from_utf8(native.stdout).unwrap().trim(), expected);
    expected
}

fn bounds_trap(source: &str, name: &str, message: &str) {
    let (program, binary) = artifact(source, name);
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

#[test]
fn l97_1_escapes_embedded_nul_subslice_and_zero_heap_trace() {
    let source = r#"
fn main() -> u32 {
    let s: &[u8] = b"hi\0\n\r\t\\\'\"\x00\xFF";
    let len = slice_len(s);
    if len != 11 {
        return 1;
    }
    let sub = slice_subslice(s, 2, 11);
    if slice_len(sub) != 9 {
        return 2;
    }
    let mut sum = 0u32;
    let mut i = 0usize;
    while i < len {
        let b = *slice_get(s, i);
        sum = sum + ((i + 1) as u32) * (b as u32);
        i = i + 1;
    }
    // Also verify subslice byte 0 is the embedded NUL and byte 8 is 0xFF.
    if *slice_get(sub, 0) != 0u8 || *slice_get(sub, 8) != 255u8 {
        return 3;
    }
    return sum;
}
"#;
    let expected_bytes: [u8; 11] = [
        b'h', b'i', 0, b'\n', b'\r', b'\t', b'\\', b'\'', b'"', 0, 0xFF,
    ];
    let expected_sum: u32 = expected_bytes
        .iter()
        .enumerate()
        .map(|(i, &b)| (i as u32 + 1) * (b as u32))
        .sum();
    let (program, binary) = artifact(source, "byte strings l97_1");
    // Interpreter with zero heap budget and heap tracing: must succeed with empty trace.
    let mut trace = Vec::new();
    let outcome = program
        .run_with_events(
            "main",
            Config::default(),
            HeapOptions {
                budget: Some(0),
                trace: true,
            },
            &mut trace,
        )
        .unwrap();
    assert!(trace.is_empty(), "expected empty VM heap trace: {trace:?}");
    let json = outcome.to_json();
    assert!(
        json.contains(&format!("\"value\":{expected_sum}")),
        "{json} vs {expected_sum}"
    );
    // Native binary with --trace-heap yes and --heap-budget 0: must match VM and have empty heap trace.
    let native = Command::new(&binary)
        .args(["--trace-heap", "yes", "--heap-budget", "0"])
        .output()
        .unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(String::from_utf8(native.stdout).unwrap().trim(), json);
    let stderr = String::from_utf8_lossy(&native.stderr);
    assert!(
        !stderr.contains("heap["),
        "expected empty native heap trace: {stderr}"
    );
}

#[test]
fn l97_2_empty_byte_string_len_subslice_and_get_trap() {
    let ok = parity(
        r#"
fn main() -> usize {
    let empty: &[u8] = b"";
    let sub = slice_subslice(empty, 0, 0);
    return slice_len(empty) + slice_len(sub);
}
"#,
        "byte strings l97_2 ok",
    );
    assert!(ok.contains("\"value\":0"), "{ok}");

    bounds_trap(
        r#"
fn main() -> u8 {
    let empty = b"";
    return *slice_get(empty, 0);
}
"#,
        "byte strings l97_2 trap",
        "slice index out of bounds",
    );
}

#[test]
fn l97_3_static_provenance_returns_mixed_branches_and_readonly() {
    // 1. Static returns without `ensures borrows`, derived subslice/get,
    //    no locking of parameters/locals/arenas, and mixed-branch `ensures borrows`.
    let result = parity(
        r#"
fn greeting() -> &[u8] {
    return b"hello";
}
fn tail() -> &[u8] {
    return slice_subslice(greeting(), 1, 5);
}
fn first_byte() -> &u8 {
    return slice_get(b"Z", 0);
}
fn label_for(v: &Vec<u8>) -> &[u8] {
    if vec_len(v) == 0 {
        return b"empty";
    }
    return b"nonempty";
}
fn pick(c: bool, v: &Vec<u8>) -> &[u8]
    ensures borrows { return <- v; }
{
    if c {
        return b"ok";
    }
    return vec_as_slice(v);
}
fn main() -> u32 {
    let mut v = vec_new::<u8>();
    // `label_for` returns @static so `v` is NOT locked!
    let lbl = label_for(&v);
    match vec_try_push(&mut v, b'X') { Some(_) => {}, None => {} };
    let t = tail();
    let z = *first_byte();
    // `pick` borrows `v`; use `p` before mutating `v` again.
    let p = pick(false, &v);
    let px = *slice_get(p, 0);
    let p2 = pick(true, &v);
    let po = *slice_get(p2, 0);
    match vec_try_push(&mut v, b'Y') { Some(_) => {}, None => {} };
    return (slice_len(lbl) as u32) * 10000
        + (slice_len(t) as u32) * 1000
        + (z as u32)
        + (px as u32)
        + (po as u32)
        + (vec_len(&v) as u32);
}
"#,
        "byte strings l97_3 ok",
    );
    let expected = 5 * 10000 + 4 * 1000 + (b'Z' as u32) + (b'X' as u32) + (b'o' as u32) + 2;
    assert!(
        result.contains(&format!("\"value\":{expected}")),
        "{result} vs {expected}"
    );

    // 2. Negative: returning non-static slice without `ensures borrows` is rejected at definition.
    rejects(
        "fn bad(v: &Vec<u8>) -> &[u8] { return vec_as_slice(v); } fn main() {}",
        Category::InvalidProgram,
        "E3010",
    );

    // 3. Negative: mixed branch returning `b"ok"` and `vec_as_slice(v)` without `ensures borrows` is rejected.
    rejects(
        r#"
fn pick_bad(c: bool, v: &Vec<u8>) -> &[u8] {
    if c { return b"ok"; }
    return vec_as_slice(v);
}
fn main() {}
"#,
        Category::InvalidProgram,
        "E3010",
    );

    // 4. Negative: `pick` with `ensures borrows { result <- v; }` DOES lock `v` at call site.
    rejects(
        r#"
fn pick(c: bool, v: &Vec<u8>) -> &[u8]
    ensures borrows { return <- v; }
{
    if c { return b"ok"; }
    return vec_as_slice(v);
}
fn main() -> u8 {
    let mut v = vec_new::<u8>();
    let p = pick(true, &v);
    let _ = vec_try_push(&mut v, 1u8);
    return *slice_get(p, 0);
}
"#,
        Category::InvalidProgram,
        "E3006",
    );

    // 5. Negative: read-only enforcement — passing to `&mut [u8]` or writing through `*slice_get`.
    rejects(
        "fn takes_mut(s: &mut [u8]) {} fn main() { takes_mut(b\"a\"); }",
        Category::InvalidProgram,
        "E2001",
    );
    rejects(
        "fn main() { let e = slice_get(b\"a\", 0); *e = 1u8; }",
        Category::InvalidProgram,
        "E2007",
    );
}

#[test]
fn l97_3_stdlib_bytes_and_intern_integration() {
    let dir = common::directory("byte strings stdlib integration");
    let stdlib = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .canonicalize()
        .unwrap();
    let stdlib = stdlib.to_str().unwrap().replace('\\', "/");
    let stdlib = stdlib.strip_prefix("//?/").unwrap_or(&stdlib);
    let manifest = dir.join("cappu.toml");
    std::fs::write(
        &manifest,
        format!("[modules]\nmain = \"main.cappu\"\n\n[dependencies]\nstd = \"{stdlib}\"\n"),
    )
    .unwrap();
    std::fs::write(
        dir.join("main.cappu"),
        r#"
import std::bytes;
import std::intern;

fn main() -> u32 {
    let mut buf = bytes::new();
    let _ = bytes::push_slice(&mut buf, b"hello ");
    let _ = bytes::push_slice(&mut buf, b"world");
    if bytes::len(&buf) != 11 {
        return 1;
    }
    let mut table = intern::new();
    let a = intern::intern_slice(&mut table, b"ident");
    let b = intern::intern_slice(&mut table, b"ident");
    let c = intern::intern_slice(&mut table, b"other");
    match a {
        Some(sa) => {
            match b {
                Some(sb) => {
                    match c {
                        Some(sc) => {
                            if sa == sb && sa != sc {
                                return 42;
                            }
                            return 2;
                        },
                        None => { return 3; },
                    };
                },
                None => { return 4; },
            };
        },
        None => { return 5; },
    };
}
"#,
    )
    .unwrap();
    let cappu = PathBuf::from(env!("CARGO_BIN_EXE_cappu"));
    let vm = Command::new(&cappu)
        .args(["run", manifest.to_str().unwrap(), "--fuel", "2000000"])
        .output()
        .unwrap();
    assert!(
        vm.status.success(),
        "VM failed: stdout={} stderr={}",
        String::from_utf8_lossy(&vm.stdout),
        String::from_utf8_lossy(&vm.stderr)
    );
    let expected = String::from_utf8(vm.stdout).unwrap().trim().to_owned();
    assert!(expected.contains("\"value\":42"), "{expected}");
    let exe = dir.join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let build = Command::new(&cappu)
        .args([
            "build",
            manifest.to_str().unwrap(),
            "-o",
            exe.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(
        build.status.success(),
        "build failed: {}",
        String::from_utf8_lossy(&build.stderr)
    );
    let native = Command::new(&exe).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(String::from_utf8(native.stdout).unwrap().trim(), expected);
}

#[test]
fn l97_3_static_byte_ref_locals_params_and_forwarding_chains() {
    let result = parity(
        r#"
fn read_byte(x: &u8) -> u32 {
    return *x as u32;
}
fn id_byte(x: &u8) -> &u8
    ensures borrows { return <- x; }
{
    return x;
}
fn fwd_byte(x: &u8) -> &u8
    ensures borrows { return <- x; }
{
    return id_byte(x);
}
fn static_byte_fn() -> &u8 {
    return slice_get(b"xy", 1);
}
fn main() -> u32 {
    // 1. Local-bound static &u8 dereference in all three forms + reborrow.
    let e1 = slice_get(b"ab", 1);
    let a = *e1 as u32;
    let s = b"ab";
    let e2 = slice_get(s, 1);
    let b = *e2 as u32;
    let r = static_byte_fn();
    let c = *r as u32;
    let e3 = &*e1;
    let d = *e3 as u32;
    // 2. Passing static &u8 to ordinary &u8 parameter and borrows forwarding chain.
    let p1 = read_byte(slice_get(b"ab", 0));
    let p2 = *id_byte(slice_get(b"A", 0)) as u32;
    let p3 = *fwd_byte(slice_get(b"A", 0)) as u32;
    // 3. Contrast with ordinary local &u8 through the same functions.
    let local: u8 = b'A';
    let q1 = read_byte(&local);
    let q2 = *fwd_byte(&local) as u32;
    return a + b + c + d + p1 + p2 + p3 + q1 + q2;
}
"#,
        "byte strings l97_3 static byte ref",
    );
    let expected: u32 = (b'b' as u32) * 3 + (b'y' as u32) + (b'a' as u32) + (b'A' as u32) * 4;
    assert!(
        result.contains(&format!("\"value\":{expected}")),
        "{result} vs {expected}"
    );
}

#[test]
fn l97_4_lexical_rejections_and_l97_5_identifier_non_collision() {
    for (literal, message) in [
        ("b\"a\nb\"", "printable ASCII"),
        ("b\"a\tb\"", "printable ASCII"),
        ("b\"\u{e9}\"", "printable ASCII"),
        ("b\"\\a\"", "unknown escape"),
        ("b\"\\u{41}\"", "unknown escape"),
        ("b\"\\x1\"", "two hex digits"),
        ("b\"\\xGG\"", "two hex digits"),
        ("b\"abc\"u8", "no suffix"),
        ("b\"abc", "unterminated"),
    ] {
        let source = format!("fn main() {{ let x = {literal}; }}");
        let err = rejects(&source, Category::InvalidProgram, "E0001");
        assert!(err.contains(message), "{literal}: {err}");
    }
    // `b "a"` and unprefixed `"abc"` stay unsupported (`E0002`).
    for literal in ["b \"a\"", "\"abc\""] {
        let source = format!("fn main() {{ let x = {literal}; }}");
        rejects(&source, Category::Unsupported, "E0002");
    }

    // L97 ⑤: `b` remains a normal identifier.
    let ok = parity(
        r#"
fn b() -> u32 {
    let b = 41u32;
    return b + 1u32;
}
fn main() -> u32 {
    return b();
}
"#,
        "byte strings l97_5",
    );
    assert!(ok.contains("\"value\":42"), "{ok}");
}

#[test]
fn l97_6_out_of_bounds_traps_on_both_backends() {
    bounds_trap(
        r#"
fn main() -> u8 {
    return *slice_get(b"abc", 3);
}
"#,
        "byte strings l97_6 get",
        "slice index out of bounds",
    );
    bounds_trap(
        r#"
fn main() -> usize {
    return slice_len(slice_subslice(b"abc", 2, 4));
}
"#,
        "byte strings l97_6 subslice",
        "slice range out of bounds",
    );
}

#[test]
fn entry_boundary_rejects_reference_results_on_both_backends() {
    for source in [
        "fn main() -> &[u8] { return b\"hi\"; }",
        "fn main() -> &[u8] { return slice_subslice(b\"abc\", 1, 3); }",
        "fn first() -> &u8 { return slice_get(b\"Z\", 0); } fn main() -> &u8 { return first(); }",
    ] {
        // The source is well formed; only the CLI entry boundary rejects it.
        let program = compile(source).unwrap();
        let vm = program.run("main", Config::default()).unwrap_err();
        let native = program
            .emit_c11("main", &BTreeMap::new(), "entry-reference.cappu")
            .unwrap_err();
        assert_eq!(vm.code, "E4001", "{source}: {vm:?}");
        assert_eq!(native.code, "E4001", "{source}: {native:?}");
        assert_eq!(
            vm.message,
            "entry result cannot display a borrowed reference"
        );
        assert_eq!(native.message, vm.message);
    }
}

#[test]
fn unreachable_functions_emit_no_byte_string_constants() {
    let dead_only = r#"
fn unused() -> usize {
    let s: &[u8] = b"abc";
    return slice_len(s);
}
fn main() -> usize {
    return 1;
}
"#;
    let c = compile(dead_only)
        .unwrap()
        .emit_c11("main", &BTreeMap::new(), "dead-bytes.cappu")
        .unwrap();
    assert!(!c.contains("cp_bs"), "{c}");
    assert!(parity(dead_only, "byte strings dead only").contains(r#""value":1"#));

    // The live constant keeps its emission-order name next to the dead one.
    let mixed = r#"
fn unused() -> &[u8] {
    return b"dead";
}
fn live() -> &[u8] {
    return b"live!";
}
fn main() -> usize {
    return slice_len(live());
}
"#;
    let c = compile(mixed)
        .unwrap()
        .emit_c11("main", &BTreeMap::new(), "mixed-bytes.cappu")
        .unwrap();
    assert!(!c.contains("cp_bs0"), "{c}");
    assert!(c.contains("static const uint8_t cp_bs1[5]"), "{c}");
    assert!(parity(mixed, "byte strings mixed reachability").contains(r#""value":5"#));
}

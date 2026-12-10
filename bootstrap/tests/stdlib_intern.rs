//! RFC #120 P1 stdlib::intern — bytes -> usize interner parity tests on both
//! Stage 0 interpreter and C11 native binary (including rehash, zero-copy
//! pool_view slicing, and transactional OOM rollback).
mod common;

use std::{
    fs,
    path::{Path, PathBuf},
    process::Command,
};

fn cappu() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_cappu"))
}

fn project(main_source: &str, label: &str) -> PathBuf {
    let dir = common::directory(label);
    let stdlib = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .canonicalize()
        .unwrap();
    let stdlib = stdlib.to_str().unwrap().replace('\\', "/");
    let stdlib = stdlib.strip_prefix("//?/").unwrap_or(&stdlib);
    fs::write(
        dir.join("cappu.toml"),
        format!("[modules]\nmain = \"main.cappu\"\n\n[dependencies]\nstd = \"{stdlib}\"\n"),
    )
    .unwrap();
    fs::write(dir.join("main.cappu"), main_source).unwrap();
    dir.join("cappu.toml")
}

fn run_parity(main_source: &str, label: &str, heap_budget: Option<usize>) -> String {
    let manifest = project(main_source, label);
    let dir = manifest.parent().unwrap();

    let mut vm_cmd = Command::new(cappu());
    vm_cmd
        .arg("run")
        .arg(&manifest)
        .arg("--fuel")
        .arg("2000000");
    if let Some(budget) = heap_budget {
        vm_cmd.arg("--heap-budget").arg(budget.to_string());
    }
    let vm_res = vm_cmd.output().unwrap();
    assert!(
        vm_res.status.success(),
        "VM failed: stdout={} stderr={}",
        String::from_utf8_lossy(&vm_res.stdout),
        String::from_utf8_lossy(&vm_res.stderr)
    );
    let vm_stdout = String::from_utf8(vm_res.stdout).unwrap().trim().to_owned();

    let exe = dir.join(format!("app{}", std::env::consts::EXE_SUFFIX));
    let build_res = Command::new(cappu())
        .arg("build")
        .arg(&manifest)
        .arg("-o")
        .arg(&exe)
        .output()
        .unwrap();
    assert!(
        build_res.status.success(),
        "build failed: stdout={} stderr={}",
        String::from_utf8_lossy(&build_res.stdout),
        String::from_utf8_lossy(&build_res.stderr)
    );

    let mut nat_cmd = Command::new(&exe);
    nat_cmd.arg("--fuel").arg("2000000");
    if let Some(budget) = heap_budget {
        nat_cmd.arg("--heap-budget").arg(budget.to_string());
    }
    let nat_res = nat_cmd.output().unwrap();
    assert!(
        nat_res.status.success(),
        "native failed: stdout={} stderr={}",
        String::from_utf8_lossy(&nat_res.stdout),
        String::from_utf8_lossy(&nat_res.stderr)
    );
    let nat_stdout = String::from_utf8(nat_res.stdout).unwrap().trim().to_owned();
    assert_eq!(nat_stdout, vm_stdout, "VM and C11 stdout must match");
    vm_stdout
}

#[test]
fn stdlib_intern_dedup_rehash_and_zero_copy_view() {
    let source = r#"
import std::bytes as bytes;
import std::intern as intern;

fn main() -> u32 {
    let mut t = intern::new();
    if !intern::is_empty(&t) || intern::len(&t) != 0 { return 1; }

    // Empty byte sequence interned as id 0.
    let empty = bytes::new();
    match intern::lookup_bytes(&t, &empty) { Some(_) => { return 2; }, None => {} };
    let mut empty_id = 999usize;
    match intern::intern_bytes(&mut t, &empty) {
        Some(id) => { empty_id = id; },
        None => { return 3; },
    };
    if empty_id != 0 || intern::len(&t) != 1 { return 4; }
    // Re-interning empty returns same id 0.
    match intern::intern_bytes(&mut t, &empty) {
        Some(id) => { if id != 0 { return 5; } },
        None => { return 6; },
    };

    // Insert 40 distinct entries (triggers multiple rehashes: 16 -> 32 -> 64).
    let mut i = 0u32;
    while i < 40 {
        let mut buf = bytes::new();
        if !bytes::push_byte(&mut buf, b'k') || !bytes::push_u32_dec(&mut buf, i) { return 7; }
        match intern::intern_bytes(&mut t, &buf) {
            Some(id) => {
                if id != (i as usize) + 1 { return 8; }
            },
            None => { return 9; },
        };
        i = i + 1;
    }
    if intern::len(&t) != 41 { return 10; }

    // Verify dedup + lookup + copy_to_bytes + zero-copy pool_view on every entry.
    let mut j = 0u32;
    while j < 40 {
        let mut buf = bytes::new();
        if !bytes::push_byte(&mut buf, b'k') || !bytes::push_u32_dec(&mut buf, j) { return 11; }
        let expected_id = (j as usize) + 1;
        match intern::lookup_bytes(&t, &buf) {
            Some(id) => { if id != expected_id { return 12; } },
            None => { return 13; },
        };
        match intern::intern_bytes(&mut t, &buf) {
            Some(id) => { if id != expected_id { return 14; } },
            None => { return 15; },
        };
        let mut copied = bytes::new();
        if !intern::copy_to_bytes(&t, expected_id, &mut copied) { return 16; }
        if !bytes::eq_bytes(&copied, &buf) { return 17; }

        let mut st = 0usize;
        let mut ln = 0usize;
        match intern::entry_start(&t, expected_id) {
            Some(v) => { st = v; },
            None => { return 18; },
        };
        match intern::entry_len(&t, expected_id) {
            Some(v) => { ln = v; },
            None => { return 19; },
        };
        let view = slice_subslice(vec_as_slice(intern::pool_view(&t)), st, st + ln);
        if !bytes::eq_slice(&buf, view) { return 20; }
        j = j + 1;
    }

    // Out-of-bounds id queries return None / false cleanly.
    match intern::entry_start(&t, 999) { Some(_) => { return 21; }, None => {} };
    match intern::entry_len(&t, 999) { Some(_) => { return 22; }, None => {} };
    if intern::eq_slice(&t, 999, vec_as_slice(bytes::view(&empty))) { return 23; }
    return 0;
}
"#;
    let out = run_parity(source, "stdlib_intern_basic", None);
    assert!(out.contains("\"value\":0"), "unexpected stdout: {out}");
}

#[test]
fn stdlib_intern_oom_preserves_existing_table() {
    let source = r#"
import std::bytes as bytes;
import std::intern as intern;

fn main() -> u32 {
    let mut t = intern::new();
    let mut first = bytes::new();
    if !bytes::push_byte(&mut first, b'a') || !bytes::push_byte(&mut first, b'b') { return 1; }
    match intern::intern_bytes(&mut t, &first) {
        Some(id) => { if id != 0 { return 2; } },
        None => { return 3; },
    };

    // Keep inserting distinct entries until heap budget hits OOM; the failing
    // call must return None and leave `len` and existing lookup intact.
    let mut hit_oom = false;
    let mut i = 0u32;
    while i < 200 {
        let mut key = bytes::new();
        if !bytes::push_byte(&mut key, b'x') || !bytes::push_u32_dec(&mut key, i) {
            hit_oom = true;
            i = 200;
        } else {
            let before = intern::len(&t);
            match intern::intern_bytes(&mut t, &key) {
                Some(_) => { i = i + 1; },
                None => {
                    if intern::len(&t) != before { return 4; }
                    hit_oom = true;
                    i = 200;
                },
            };
        }
    }
    if !hit_oom { return 5; }
    match intern::lookup_bytes(&t, &first) {
        Some(id) => { if id != 0 { return 6; } },
        None => { return 7; },
    };
    return 0;
}
"#;
    let out = run_parity(source, "stdlib_intern_oom", Some(12));
    assert!(out.contains("\"value\":0"), "unexpected stdout: {out}");
}

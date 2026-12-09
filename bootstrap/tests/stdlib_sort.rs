//! RFC #120 P1 stdlib::sort — fixed-comparison in-place heapsort and binary
//! search parity tests on both Stage 0 interpreter and C11 native binary.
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

fn run_parity(main_source: &str, label: &str) -> String {
    let manifest = project(main_source, label);
    let dir = manifest.parent().unwrap();

    let vm_res = Command::new(cappu())
        .arg("run")
        .arg(&manifest)
        .arg("--fuel")
        .arg("2000000")
        .output()
        .unwrap();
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

    let nat_res = Command::new(&exe)
        .arg("--fuel")
        .arg("2000000")
        .output()
        .unwrap();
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
fn stdlib_sort_and_binary_search_u32_i32_usize_boundaries() {
    let source = r#"
import std::sort as sort;

fn push_u32(v: &mut Vec<u32>, x: u32) -> bool {
    match vec_try_push(v, x) { Some(_) => { return false; }, None => { return true; } };
}

fn push_i32(v: &mut Vec<i32>, x: i32) -> bool {
    match vec_try_push(v, x) { Some(_) => { return false; }, None => { return true; } };
}

fn push_usize(v: &mut Vec<usize>, x: usize) -> bool {
    match vec_try_push(v, x) { Some(_) => { return false; }, None => { return true; } };
}

fn main() -> u32 {
    // 1. Empty & 1-element edge cases.
    let mut empty = vec_new::<u32>();
    sort::sort_u32(&mut empty);
    if !sort::is_sorted_u32(vec_as_slice(&empty)) { return 1; }
    match sort::binary_search_u32(vec_as_slice(&empty), 5) {
        Ok(_) => { return 2; },
        Err(pos) => { if pos != 0 { return 3; } },
    };

    let mut single = vec_new::<u32>();
    if !push_u32(&mut single, 42) { return 4; }
    sort::sort_u32(&mut single);
    match sort::binary_search_u32(vec_as_slice(&single), 42) {
        Ok(idx) => { if idx != 0 { return 5; } },
        Err(_) => { return 6; },
    };

    // 2. Duplicates & reverse order on u32 (with u32::MAX).
    let mut u = vec_new::<u32>();
    if !push_u32(&mut u, 4294967295)
        || !push_u32(&mut u, 7)
        || !push_u32(&mut u, 3)
        || !push_u32(&mut u, 7)
        || !push_u32(&mut u, 0)
        || !push_u32(&mut u, 7)
        || !push_u32(&mut u, 1)
    {
        return 7;
    }
    if sort::is_sorted_u32(vec_as_slice(&u)) { return 8; }
    sort::sort_u32(&mut u);
    if !sort::is_sorted_u32(vec_as_slice(&u)) { return 9; }
    // Expected: [0, 1, 3, 7, 7, 7, 4294967295]
    if vec_get_copy(&u, 0) != 0
        || vec_get_copy(&u, 1) != 1
        || vec_get_copy(&u, 2) != 3
        || vec_get_copy(&u, 3) != 7
        || vec_get_copy(&u, 5) != 7
        || vec_get_copy(&u, 6) != 4294967295
    {
        return 10;
    }
    // lower_bound finds FIRST occurrence of duplicate 7 (index 3).
    if sort::lower_bound_u32(vec_as_slice(&u), 7) != 3 { return 11; }
    match sort::binary_search_u32(vec_as_slice(&u), 7) {
        Ok(idx) => { if idx != 3 { return 12; } },
        Err(_) => { return 13; },
    };
    match sort::binary_search_u32(vec_as_slice(&u), 4) {
        Ok(_) => { return 14; },
        Err(pos) => { if pos != 3 { return 15; } },
    };

    // 3. Signed i32 extremes (i32::MIN, -1, 0, i32::MAX).
    let mut s = vec_new::<i32>();
    if !push_i32(&mut s, 2147483647)
        || !push_i32(&mut s, 0)
        || !push_i32(&mut s, -2147483648)
        || !push_i32(&mut s, -1)
        || !push_i32(&mut s, 5)
    {
        return 16;
    }
    sort::sort_i32(&mut s);
    if !sort::is_sorted_i32(vec_as_slice(&s)) { return 17; }
    if vec_get_copy(&s, 0) != -2147483648
        || vec_get_copy(&s, 1) != -1
        || vec_get_copy(&s, 2) != 0
        || vec_get_copy(&s, 3) != 5
        || vec_get_copy(&s, 4) != 2147483647
    {
        return 18;
    }
    match sort::binary_search_i32(vec_as_slice(&s), -2147483648) {
        Ok(idx) => { if idx != 0 { return 19; } },
        Err(_) => { return 20; },
    };

    // 4. 64-bit usize extremes (0, 2^32, usize::MAX).
    let mut z = vec_new::<usize>();
    if !push_usize(&mut z, 18446744073709551615)
        || !push_usize(&mut z, 4294967296)
        || !push_usize(&mut z, 0)
        || !push_usize(&mut z, 100)
    {
        return 21;
    }
    sort::sort_usize(&mut z);
    if !sort::is_sorted_usize(vec_as_slice(&z)) { return 22; }
    match sort::binary_search_usize(vec_as_slice(&z), 18446744073709551615) {
        Ok(idx) => { if idx != 3 { return 23; } },
        Err(_) => { return 24; },
    };
    return 0;
}
"#;
    let out = run_parity(source, "stdlib_sort_boundaries");
    assert!(out.contains("\"value\":0"), "unexpected stdout: {out}");
}

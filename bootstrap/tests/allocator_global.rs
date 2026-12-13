//! D056 / L95 Unit 1 acceptance tests: `Global` ZST handle, `Owned<T, Global>` /
//! `Vec<T, Global>` type identity & internal ABI sizes, and linear `Block<Global>`
//! allocation, grow failure preservation, ZST zero-crossing transitions, and
//! `--heap-budget` / `--trace-heap` parity between VM and C11 native binary.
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

fn run_parity_traced(
    main_source: &str,
    label: &str,
    heap_budget: Option<usize>,
) -> (String, String, PathBuf) {
    let manifest = project(main_source, label);
    let dir = manifest.parent().unwrap();

    let mut vm_cmd = Command::new(cappu());
    vm_cmd
        .arg("run")
        .arg(&manifest)
        .arg("--trace-heap")
        .arg("yes");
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
    let vm_stderr = String::from_utf8(vm_res.stderr)
        .unwrap()
        .replace("\r\n", "\n");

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
    nat_cmd.arg("--trace-heap").arg("yes");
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
    let nat_stderr = String::from_utf8(nat_res.stderr)
        .unwrap()
        .replace("\r\n", "\n");

    assert_eq!(nat_stdout, vm_stdout, "VM and C11 stdout JSON must match");
    assert_eq!(
        nat_stderr, vm_stderr,
        "VM and C11 heap trace must match line-for-line"
    );
    (vm_stdout, vm_stderr, exe.with_extension("c"))
}

fn check_rejects(main_source: &str, label: &str, expected_code: &str) {
    let manifest = project(main_source, label);
    let res = Command::new(cappu())
        .arg("check")
        .arg(&manifest)
        .output()
        .unwrap();
    assert!(
        !res.status.success(),
        "expected rejection {expected_code}, but check succeeded"
    );
    let stderr = String::from_utf8_lossy(&res.stderr);
    assert!(
        stderr.contains(expected_code),
        "expected {expected_code} in stderr, got: {stderr}"
    );
}

#[test]
fn l95_owned_and_vec_global_identity_and_abi_sizes() {
    let source = r#"
import std::alloc as alloc;

// Global is a 0-byte ZST: embedding it in a struct adds 0 bytes of storage.
type PairWithGlobal = {
    h: Global,
    v: Vec<u32, Global>,
    o: Owned<u32, Global>,
};

fn take_default_vec(v: Vec<u32>) -> usize {
    return vec_len(&v);
}

fn take_explicit_owned(o: Owned<u32, Global>) -> u32 {
    return owned_into_inner(o);
}

fn main() -> u32 {
    let h: Global = alloc::global();
    let mut v: Vec<u32, Global> = vec_new::<u32>();
    match vec_try_push(&mut v, 10) { Some(_) => { return 1; }, None => {} };
    match vec_try_push(&mut v, 20) { Some(_) => { return 2; }, None => {} };
    match heap_reserve::<u32>() {
        Some(slot) => {
            let o: Owned<u32> = heap_init(slot, 42);
            let p = PairWithGlobal { h: h, v: v, o: o };
            let len = take_default_vec(p.v);
            let val = take_explicit_owned(p.o);
            return (len as u32) * 100 + val;
        },
        None => { return 3; },
    };
}
"#;
    let (stdout, _trace, c_path) = run_parity_traced(source, "l95_global_abi", None);
    assert!(
        stdout.contains("\"value\":242"),
        "unexpected stdout: {stdout}"
    );
    // Verify generated C11 contains static assertions for exact D056 ABI sizes:
    // Owned<u32, Global> = 1*usize, Vec<u32, Global> = 3*usize, PairWithGlobal = 4*usize (Global erased).
    let c_src = fs::read_to_string(&c_path).unwrap();
    let ptr = std::mem::size_of::<usize>();
    assert!(
        c_src.contains("sizeof(cp_t") && c_src.contains(&format!("== {}", 4 * ptr)),
        "expected _Static_assert for PairWithGlobal == 4*usize (Global erased)"
    );
    assert!(
        c_src.contains(&format!("== {}", 3 * ptr)),
        "expected _Static_assert for Vec<u32, Global> == 3*usize"
    );
}

#[test]
fn l95_block_alloc_grow_oom_preservation_and_trace_parity() {
    let source = r#"
import std::alloc as alloc;

fn main() -> u32 {
    let h = alloc::global();
    // Invalid layouts must fail cleanly with err_invalid_layout (2) and emit zero heap events.
    match alloc::alloc(h, alloc::layout(16, 0)) {
        Ok(b) => { alloc::dealloc(b); return 1; },
        Err(e) => { if e != alloc::err_invalid_layout() { return 2; } },
    };
    match alloc::alloc(h, alloc::layout(16, 3)) {
        Ok(b) => { alloc::dealloc(b); return 3; },
        Err(e) => { if e != alloc::err_invalid_layout() { return 4; } },
    };

    // Allocate 32 bytes (consumes budget 1/1).
    match alloc::alloc(h, alloc::layout(32, 8)) {
        Err(_) => { return 5; },
        Ok(b1) => {
            if alloc::size(&b1) != 32 || alloc::align(&b1) != 8 {
                alloc::dealloc(b1);
                return 6;
            }
            // Grow with budget exhausted must fail with OutOfMemory (1) and return the EXACT original block.
            match alloc::grow(b1, alloc::layout(64, 8)) {
                Ok(b) => { alloc::dealloc(b); return 7; },
                Err(f) => {
                    if f.error != alloc::err_out_of_memory() {
                        alloc::dealloc(f.block);
                        return 8;
                    }
                    if alloc::size(&f.block) != 32 || alloc::align(&f.block) != 8 {
                        alloc::dealloc(f.block);
                        return 9;
                    }
                    alloc::dealloc(f.block);
                    return 0;
                },
            };
        },
    };
}
"#;
    let (stdout, trace, _) = run_parity_traced(source, "l95_grow_oom", Some(1));
    assert!(
        stdout.contains("\"value\":0"),
        "unexpected stdout: {stdout}"
    );
    assert_eq!(
        trace,
        "heap[allocated:32:8]\nheap[failed:64:8]\nheap[released]\n"
    );
}

#[test]
fn l95_zst_and_zero_crossing_transitions() {
    let source = r#"
import std::alloc as alloc;

fn main() -> u32 {
    let h = alloc::global();
    // 1. Pure ZST lifecycle: alloc(0) -> grow(0->0) -> dealloc(0) must emit ZERO heap events.
    match alloc::alloc(h, alloc::layout(0, 4)) {
        Err(_) => { return 1; },
        Ok(z0) => {
            match alloc::grow(z0, alloc::layout(0, 8)) {
                Err(f) => { alloc::dealloc(f.block); return 2; },
                Ok(z1) => {
                    if alloc::size(&z1) != 0 || alloc::align(&z1) != 8 {
                        alloc::dealloc(z1);
                        return 3;
                    }
                    alloc::dealloc(z1);
                },
            };
        },
    };

    // 2. Zero-crossing OOM: alloc(0) -> grow(0->64) under budget 0 fails and keeps size==0.
    // Covered in dedicated budget-0 test below.
    // 3. Zero-crossing: alloc(0) -> grow(0->64) -> grow(64->0) -> dealloc(0)
    // Must emit exactly one allocated:64:8 and one released.
    match alloc::alloc(h, alloc::layout(0, 8)) {
        Err(_) => { return 4; },
        Ok(b0) => {
            match alloc::grow(b0, alloc::layout(64, 8)) {
                Err(f) => { alloc::dealloc(f.block); return 5; },
                Ok(b64) => {
                    if alloc::size(&b64) != 64 || alloc::align(&b64) != 8 {
                        alloc::dealloc(b64);
                        return 6;
                    }
                    match alloc::grow(b64, alloc::layout(0, 4)) {
                        Err(f) => { alloc::dealloc(f.block); return 7; },
                        Ok(b_zero) => {
                            if alloc::size(&b_zero) != 0 || alloc::align(&b_zero) != 4 {
                                alloc::dealloc(b_zero);
                                return 8;
                            }
                            alloc::dealloc(b_zero);
                            return 0;
                        },
                    };
                },
            };
        },
    };
}
"#;
    let (stdout, trace, _) = run_parity_traced(source, "l95_zst_crossing", None);
    assert!(
        stdout.contains("\"value\":0"),
        "unexpected stdout: {stdout}"
    );
    assert_eq!(trace, "heap[allocated:64:8]\nheap[released]\n");

    // 3. Zero-crossing 0 -> 64 under --heap-budget 0 must fail with OutOfMemory,
    // keep size == 0, and subsequent dealloc(0) must emit no release event.
    let zst_oom = r#"
import std::alloc as alloc;
fn main() -> u32 {
    let h = alloc::global();
    // Overflow layout (size + align - 1 > isize::MAX) must fail as InvalidLayout with zero events.
    match alloc::alloc(h, alloc::layout(18446744073709551615, 8)) {
        Ok(b) => { alloc::dealloc(b); return 1; },
        Err(e) => { if e != alloc::err_invalid_layout() { return 2; } },
    };
    match alloc::alloc(h, alloc::layout(0, 8)) {
        Err(_) => { return 3; },
        Ok(z) => {
            match alloc::grow(z, alloc::layout(64, 8)) {
                Ok(b) => { alloc::dealloc(b); return 4; },
                Err(f) => {
                    if f.error != alloc::err_out_of_memory() || alloc::size(&f.block) != 0 {
                        alloc::dealloc(f.block);
                        return 5;
                    }
                    alloc::dealloc(f.block);
                    return 0;
                },
            };
        },
    };
}
"#;
    let (oom_out, oom_trace, _) = run_parity_traced(zst_oom, "l95_zst_oom", Some(0));
    assert!(
        oom_out.contains("\"value\":0"),
        "unexpected stdout: {oom_out}"
    );
    assert_eq!(oom_trace, "heap[failed:64:8]\n");
}

#[test]
fn l95_over_aligned_32_64_4096_alloc_grow_zero_crossing_and_oom_parity() {
    let source = r#"
import std::alloc as alloc;

fn main() -> u32 {
    let h = alloc::global();

    // 1. Direct over-aligned alloc (align = 32) and dealloc.
    match alloc::alloc(h, alloc::layout(8, 32)) {
        Err(_) => { return 1; },
        Ok(b32) => {
            if alloc::size(&b32) != 8 || alloc::align(&b32) != 32 {
                alloc::dealloc(b32);
                return 2;
            }
            alloc::dealloc(b32);
        },
    };

    // 2. Grow from (8, 8) -> (64, 64) and verify metadata.
    match alloc::alloc(h, alloc::layout(8, 8)) {
        Err(_) => { return 3; },
        Ok(b8) => {
            match alloc::grow(b8, alloc::layout(64, 64)) {
                Err(f) => { alloc::dealloc(f.block); return 4; },
                Ok(b64) => {
                    if alloc::size(&b64) != 64 || alloc::align(&b64) != 64 {
                        alloc::dealloc(b64);
                        return 5;
                    }
                    alloc::dealloc(b64);
                },
            };
        },
    };

    // 3. Zero-crossing with page alignment 4096: (0, 4096) -> (32, 4096) -> (0, 64) -> dealloc(0).
    match alloc::alloc(h, alloc::layout(0, 4096)) {
        Err(_) => { return 6; },
        Ok(z4096) => {
            match alloc::grow(z4096, alloc::layout(32, 4096)) {
                Err(f) => { alloc::dealloc(f.block); return 7; },
                Ok(b4096) => {
                    if alloc::size(&b4096) != 32 || alloc::align(&b4096) != 4096 {
                        alloc::dealloc(b4096);
                        return 8;
                    }
                    match alloc::grow(b4096, alloc::layout(0, 64)) {
                        Err(f) => { alloc::dealloc(f.block); return 9; },
                        Ok(z64) => {
                            if alloc::size(&z64) != 0 || alloc::align(&z64) != 64 {
                                alloc::dealloc(z64);
                                return 10;
                            }
                            alloc::dealloc(z64);
                            return 0;
                        },
                    };
                },
            };
        },
    };
}
"#;
    let (stdout, trace, _) = run_parity_traced(source, "l95_over_aligned", None);
    assert!(
        stdout.contains("\"value\":0"),
        "unexpected stdout: {stdout}"
    );
    assert_eq!(
        trace,
        "heap[allocated:8:32]\n\
         heap[released]\n\
         heap[allocated:8:8]\n\
         heap[allocated:64:64]\n\
         heap[released]\n\
         heap[released]\n\
         heap[allocated:32:4096]\n\
         heap[released]\n"
    );

    // 4. OOM failure preservation on over-aligned grow (64, 64) -> (128, 4096) under budget 1.
    let oom_src = r#"
import std::alloc as alloc;
fn main() -> u32 {
    let h = alloc::global();
    match alloc::alloc(h, alloc::layout(64, 64)) {
        Err(_) => { return 1; },
        Ok(b) => {
            match alloc::grow(b, alloc::layout(128, 4096)) {
                Ok(g) => { alloc::dealloc(g); return 2; },
                Err(f) => {
                    if f.error != alloc::err_out_of_memory()
                        || alloc::size(&f.block) != 64
                        || alloc::align(&f.block) != 64
                    {
                        alloc::dealloc(f.block);
                        return 3;
                    }
                    alloc::dealloc(f.block);
                    return 0;
                },
            };
        },
    };
}
"#;
    let (oom_out, oom_trace, _) = run_parity_traced(oom_src, "l95_over_aligned_oom", Some(1));
    assert!(
        oom_out.contains("\"value\":0"),
        "unexpected stdout: {oom_out}"
    );
    assert_eq!(
        oom_trace,
        "heap[allocated:64:64]\nheap[failed:128:4096]\nheap[released]\n"
    );
}

#[test]
fn l95_static_rejections_linear_block_and_invalid_allocator_arg() {
    // 1. Implicit drop of linear Block<Global> is rejected (E3002).
    check_rejects(
        r#"
import std::alloc as alloc;
fn main() {
    match alloc::alloc(alloc::global(), alloc::layout(16, 8)) {
        Ok(b) => { let _ = alloc::size(&b); },
        Err(_) => {},
    };
}
"#,
        "l95_reject_leak",
        "E3002",
    );

    // 2. Double dealloc of Block<Global> is rejected (E3001).
    check_rejects(
        r#"
import std::alloc as alloc;
fn main() {
    match alloc::alloc(alloc::global(), alloc::layout(16, 8)) {
        Ok(b) => {
            alloc::dealloc(b);
            alloc::dealloc(b);
        },
        Err(_) => {},
    };
}
"#,
        "l95_reject_double_free",
        "E3001",
    );

    // 3. Live borrow during grow or dealloc is rejected (E3006).
    check_rejects(
        r#"
import std::alloc as alloc;
fn main() {
    match alloc::alloc(alloc::global(), alloc::layout(16, 8)) {
        Ok(b) => {
            let mut blk = b;
            let r = &blk;
            let _ = block_try_grow(&mut blk, 32, 8);
            let _ = alloc::size(r);
            alloc::dealloc(blk);
        },
        Err(_) => {},
    };
}
"#,
        "l95_reject_grow_while_borrowed",
        "E3006",
    );

    // 4. Invalid allocator type argument on Vec / Owned / Block is rejected (E2012).
    check_rejects(
        "fn bad(v: Vec<u32, u32>) -> usize { return vec_len(&v); } fn main() {}",
        "l95_reject_bad_vec_alloc",
        "E2012",
    );
    check_rejects(
        "fn bad(o: Owned<u32, bool>) -> u32 { return owned_into_inner(o); } fn main() {}",
        "l95_reject_bad_owned_alloc",
        "E2012",
    );
    check_rejects(
        "fn bad(b: Block<u32>) { block_dealloc(b); } fn main() {}",
        "l95_reject_bad_block_alloc",
        "E2012",
    );
}

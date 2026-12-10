use std::{
    fs,
    io::Read,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::atomic::{AtomicUsize, Ordering},
};

static COUNTER: AtomicUsize = AtomicUsize::new(0);

fn bin() -> &'static str {
    env!("CARGO_BIN_EXE_cappu")
}

fn temp_dir(tag: &str) -> PathBuf {
    let id = COUNTER.fetch_add(1, Ordering::Relaxed);
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../build/tests/stdlib_io")
        .join(format!("{tag}_{}_{id}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir
}

fn write_project(dir: &Path, source: &str) -> PathBuf {
    let stdlib = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .canonicalize()
        .unwrap();
    let stdlib_str = stdlib.to_string_lossy().replace('\\', "/");
    let manifest = format!(
        "[package]\nname = \"stdlib-io-test\"\n\n[modules]\nmain = \"main.cappu\"\n\n[dependencies]\nstd = \"{stdlib_str}\"\n"
    );
    fs::write(dir.join("cappu.toml"), manifest).unwrap();
    fs::write(dir.join("main.cappu"), source).unwrap();
    dir.join("cappu.toml")
}

fn build_native(manifest: &Path, dir: &Path, name: &str) -> PathBuf {
    let exe = dir.join(format!("{name}{}", std::env::consts::EXE_SUFFIX));
    let build = Command::new(bin())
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
        "build failed: stdout={} stderr={}",
        String::from_utf8_lossy(&build.stdout),
        String::from_utf8_lossy(&build.stderr)
    );
    exe
}

#[test]
fn stdlib_io_argv_and_stdio_parity() {
    let source = r#"
import std::io as io;
import std::result as result;

fn push_byte(buf: &mut Vec<u8>, b: u8) -> bool {
    match vec_try_push(buf, b) {
        None => { return true; },
        Some(_) => { return false; },
    };
}

fn check_bytes(buf: &Vec<u8>, expected_len: usize, first: u8, last: u8) -> bool {
    if vec_len(buf) != expected_len {
        return false;
    }
    if expected_len == 0 {
        return true;
    }
    return vec_get_copy(buf, 0) == first && vec_get_copy(buf, expected_len - 1) == last;
}

fn kind_id(err: io::IoError) -> u8 {
    match err {
        NotFound => { return 1; },
        PermissionDenied => { return 2; },
        AlreadyExists => { return 3; },
        OutOfMemory => { return 4; },
        InvalidPath => { return 5; },
        IsDirectory => { return 6; },
        IoFailure => { return 7; },
        OutOfBounds => { return 8; },
    };
}

fn main() -> u32 {
    if io::arg_count() != 3 {
        return 10;
    }

    let mut sep = vec_new::<u8>();
    if !push_byte(&mut sep, 10) { return 11; }

    match io::arg(0) {
        Ok(a0) => {
            if !check_bytes(&a0, 5, 102, 116) { return 12; }
            match io::write_stdout_owned(a0) {
                Ok(_) => {},
                Err(_) => { return 13; },
            };
        },
        Err(_) => { return 14; },
    };
    match io::write_stdout(&sep) {
        Ok(_) => {},
        Err(_) => { return 15; },
    };

    match io::arg(1) {
        Ok(a1) => {
            if vec_len(&a1) != 0 { return 16; }
        },
        Err(_) => { return 17; },
    };

    match io::arg(2) {
        Ok(a2) => {
            if !check_bytes(&a2, 11, 45, 101) { return 18; }
            match io::write_stderr_owned(a2) {
                Ok(_) => {},
                Err(_) => { return 19; },
            };
        },
        Err(_) => { return 20; },
    };
    match io::write_stderr(&sep) {
        Ok(_) => {},
        Err(_) => { return 21; },
    };

    let mut sentinel = vec_new::<u8>();
    if !push_byte(&mut sentinel, 88) { return 22; }
    if !push_byte(&mut sentinel, 89) { return 23; }
    match io::arg_into(3, sentinel) {
        Ok(_) => { return 24; },
        Err(err) => {
            if kind_id(err.kind) != 8 { return 25; }
            if io::error_code(err.kind) != 8 { return 26; }
            if !check_bytes(&err.buffer, 2, 88, 89) { return 27; }
        },
    };

    io::set_exit(7);
    return 0;
}
"#;
    let dir = temp_dir("argv_stdio");
    let manifest = write_project(&dir, source);
    let exe = build_native(&manifest, &dir, "argv_stdio");

    let vm = Command::new(bin())
        .args([
            "run",
            manifest.to_str().unwrap(),
            "--fuel",
            "2000000",
            "--",
            "first",
            "",
            "--flag-like",
        ])
        .output()
        .unwrap();
    let nat = Command::new(&exe)
        .args(["--fuel", "2000000", "--", "first", "", "--flag-like"])
        .output()
        .unwrap();

    assert_eq!(
        vm.status.code(),
        Some(7),
        "VM stderr: {}",
        String::from_utf8_lossy(&vm.stderr)
    );
    assert_eq!(
        nat.status.code(),
        Some(7),
        "native stderr: {}",
        String::from_utf8_lossy(&nat.stderr)
    );

    let vm_out = String::from_utf8(vm.stdout).unwrap();
    let nat_out = String::from_utf8(nat.stdout).unwrap();
    let vm_err = String::from_utf8(vm.stderr).unwrap();
    let nat_err = String::from_utf8(nat.stderr).unwrap();

    assert!(
        vm_out.starts_with("first\n{"),
        "unexpected VM stdout: {vm_out:?}"
    );
    assert!(
        vm_out.contains("\"value\":0"),
        "unexpected VM JSON: {vm_out:?}"
    );
    assert_eq!(vm_err, "--flag-like\n");
    assert_eq!(
        nat_out.trim_end(),
        vm_out.trim_end(),
        "VM and C11 stdout must match byte-for-byte"
    );
    assert_eq!(
        nat_err, vm_err,
        "VM and C11 stderr must match byte-for-byte"
    );
}

#[test]
fn stdlib_io_file_roundtrip_and_failure_preservation() {
    let source = r#"
import std::io as io;
import std::result as result;

fn push_byte(buf: &mut Vec<u8>, b: u8) -> bool {
    match vec_try_push(buf, b) {
        None => { return true; },
        Some(_) => { return false; },
    };
}

fn make_sentinel(a: u8, b: u8) -> Vec<u8> {
    let mut v = vec_new::<u8>();
    let _ = push_byte(&mut v, a);
    let _ = push_byte(&mut v, b);
    return v;
}

fn check_sentinel(buf: &Vec<u8>, a: u8, b: u8) -> bool {
    return vec_len(buf) == 2 && vec_get_copy(buf, 0) == a && vec_get_copy(buf, 1) == b;
}

fn main() -> u32 {
    if io::arg_count() != 5 { return 10; }
    let mut in_path = vec_new::<u8>();
    match io::arg(0) { Ok(v) => { in_path = v; }, Err(_) => { return 11; } };
    let mut out_path = vec_new::<u8>();
    match io::arg(1) { Ok(v) => { out_path = v; }, Err(_) => { return 12; } };
    let mut existing_path = vec_new::<u8>();
    match io::arg(2) { Ok(v) => { existing_path = v; }, Err(_) => { return 13; } };
    let mut missing_path = vec_new::<u8>();
    match io::arg(3) { Ok(v) => { missing_path = v; }, Err(_) => { return 14; } };
    let mut dir_path = vec_new::<u8>();
    match io::arg(4) { Ok(v) => { dir_path = v; }, Err(_) => { return 15; } };

    let mut content = vec_new::<u8>();
    match io::read_file(&in_path) {
        Ok(v) => { content = v; },
        Err(_) => { return 20; },
    };
    if vec_len(&content) != 256 { return 21; }
    let mut i: usize = 0;
    while i < 256 {
        if vec_get_copy(&content, i) != (i as u8) { return 22; }
        i = i + 1;
    }

    match io::write_file_owned(&out_path, content) {
        Ok(_) => {},
        Err(_) => { return 23; },
    };
    let mut roundtrip = vec_new::<u8>();
    match io::read_file(&out_path) {
        Ok(v) => { roundtrip = v; },
        Err(_) => { return 24; },
    };
    if vec_len(&roundtrip) != 256 { return 25; }
    if vec_get_copy(&roundtrip, 0) != 0 || vec_get_copy(&roundtrip, 255) != 255 {
        return 26;
    }

    let candidate = make_sentinel(65, 66);
    match io::write_file_owned(&existing_path, candidate) {
        Ok(_) => { return 30; },
        Err(err) => {
            if io::error_code(err.kind) != 3 { return 31; }
            if !check_sentinel(&err.buffer, 65, 66) { return 32; }
        },
    };

    let s1 = make_sentinel(11, 22);
    match io::read_file_into(&missing_path, s1) {
        Ok(_) => { return 40; },
        Err(err) => {
            if io::error_code(err.kind) != 1 { return 41; }
            if !check_sentinel(&err.buffer, 11, 22) { return 42; }
        },
    };

    let s2 = make_sentinel(33, 44);
    match io::read_file_into(&dir_path, s2) {
        Ok(_) => { return 50; },
        Err(err) => {
            if io::error_code(err.kind) != 6 { return 51; }
            if !check_sentinel(&err.buffer, 33, 44) { return 52; }
        },
    };

    let s3 = make_sentinel(55, 66);
    match io::write_file_owned(&dir_path, s3) {
        Ok(_) => { return 53; },
        Err(err) => {
            if io::error_code(err.kind) != 6 { return 54; }
            if !check_sentinel(&err.buffer, 55, 66) { return 55; }
        },
    };

    let empty_path = vec_new::<u8>();
    let s4 = make_sentinel(77, 88);
    match io::read_file_into(&empty_path, s4) {
        Ok(_) => { return 60; },
        Err(err) => {
            if io::error_code(err.kind) != 5 { return 61; }
            if !check_sentinel(&err.buffer, 77, 88) { return 62; }
        },
    };

    let mut nul_path = vec_new::<u8>();
    let _ = push_byte(&mut nul_path, 97);
    let _ = push_byte(&mut nul_path, 0);
    let _ = push_byte(&mut nul_path, 98);
    let s5 = make_sentinel(91, 92);
    match io::read_file_into(&nul_path, s5) {
        Ok(_) => { return 63; },
        Err(err) => {
            if io::error_code(err.kind) != 5 { return 64; }
            if !check_sentinel(&err.buffer, 91, 92) { return 65; }
        },
    };

    let mut bad_utf8 = vec_new::<u8>();
    let _ = push_byte(&mut bad_utf8, 255);
    let _ = push_byte(&mut bad_utf8, 254);
    let s6 = make_sentinel(93, 94);
    match io::write_file_owned(&bad_utf8, s6) {
        Ok(_) => { return 66; },
        Err(err) => {
            if io::error_code(err.kind) != 5 { return 67; }
            if !check_sentinel(&err.buffer, 93, 94) { return 68; }
        },
    };

    return 0;
}
"#;
    let dir = temp_dir("file_roundtrip");
    let manifest = write_project(&dir, source);
    let exe = build_native(&manifest, &dir, "file_roundtrip");

    let all_bytes: Vec<u8> = (0u8..=255u8).collect();
    let in_file = dir.join("input.bin");
    fs::write(&in_file, &all_bytes).unwrap();

    let existing_file = dir.join("existing.txt");
    let original_existing = b"do-not-clobber-existing-file";
    fs::write(&existing_file, original_existing).unwrap();

    let sub_dir = dir.join("subdir");
    fs::create_dir(&sub_dir).unwrap();

    let missing_file = dir.join("does_not_exist.bin");
    let vm_out_file = dir.join("vm_out.bin");
    let nat_out_file = dir.join("nat_out.bin");

    let vm = Command::new(bin())
        .args([
            "run",
            manifest.to_str().unwrap(),
            "--fuel",
            "2000000",
            "--",
            in_file.to_str().unwrap(),
            vm_out_file.to_str().unwrap(),
            existing_file.to_str().unwrap(),
            missing_file.to_str().unwrap(),
            sub_dir.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(
        vm.status.success(),
        "VM failed: stdout={} stderr={}",
        String::from_utf8_lossy(&vm.stdout),
        String::from_utf8_lossy(&vm.stderr)
    );
    assert_eq!(fs::read(&vm_out_file).unwrap(), all_bytes);
    assert_eq!(fs::read(&existing_file).unwrap(), original_existing);

    let nat = Command::new(&exe)
        .args([
            "--fuel",
            "2000000",
            "--",
            in_file.to_str().unwrap(),
            nat_out_file.to_str().unwrap(),
            existing_file.to_str().unwrap(),
            missing_file.to_str().unwrap(),
            sub_dir.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(
        nat.status.success(),
        "native failed: stdout={} stderr={}",
        String::from_utf8_lossy(&nat.stdout),
        String::from_utf8_lossy(&nat.stderr)
    );
    assert_eq!(fs::read(&nat_out_file).unwrap(), all_bytes);
    assert_eq!(fs::read(&existing_file).unwrap(), original_existing);

    let vm_stdout = String::from_utf8(vm.stdout).unwrap().trim().to_owned();
    let nat_stdout = String::from_utf8(nat.stdout).unwrap().trim().to_owned();
    assert!(
        vm_stdout.contains("\"value\":0"),
        "unexpected VM stdout: {vm_stdout}"
    );
    assert_eq!(nat_stdout, vm_stdout);
}

#[test]
fn stdlib_io_oom_preserves_owned_buffer() {
    let source = r#"
import std::io as io;
import std::result as result;

fn push_byte(buf: &mut Vec<u8>, b: u8) -> bool {
    match vec_try_push(buf, b) {
        None => { return true; },
        Some(_) => { return false; },
    };
}

fn main() -> u32 {
    let mut path = vec_new::<u8>();
    if !push_byte(&mut path, 97) { return 10; }

    let mut sentinel = vec_new::<u8>();
    if !push_byte(&mut sentinel, 77) { return 11; }

    let mut kept = vec_new::<u8>();
    match io::arg_into(0, sentinel) {
        Ok(_) => { return 20; },
        Err(err) => {
            if io::error_code(err.kind) != 4 { return 21; }
            if vec_len(&err.buffer) != 1 || vec_get_copy(&err.buffer, 0) != 77 {
                return 22;
            }
            kept = err.buffer;
        },
    };

    match io::read_file_into(&path, kept) {
        Ok(_) => { return 30; },
        Err(err) => {
            if io::error_code(err.kind) != 4 { return 31; }
            if vec_len(&err.buffer) != 1 || vec_get_copy(&err.buffer, 0) != 77 {
                return 32;
            }
        },
    };
    return 0;
}
"#;
    let dir = temp_dir("oom_preserve");
    fs::write(dir.join("a"), b"0123456789abcdef0123456789abcdef").unwrap();
    let manifest = write_project(&dir, source);
    let exe = build_native(&manifest, &dir, "oom_preserve");

    // Heap budget 2: 1 alloc for path ("a"), 1 alloc for sentinel ([77]),
    // leaving 0 for both arg_into and read_file_into so both hit OOM and return the sentinel!
    let vm = Command::new(bin())
        .current_dir(&dir)
        .args([
            "run",
            manifest.to_str().unwrap(),
            "--heap-budget",
            "2",
            "--",
            "abcdefghijklmnop",
        ])
        .output()
        .unwrap();
    let nat = Command::new(&exe)
        .current_dir(&dir)
        .args(["--heap-budget", "2", "--", "abcdefghijklmnop"])
        .output()
        .unwrap();

    assert!(
        vm.status.success(),
        "VM stderr: {}",
        String::from_utf8_lossy(&vm.stderr)
    );
    assert!(
        nat.status.success(),
        "native stderr: {}",
        String::from_utf8_lossy(&nat.stderr)
    );
    let vm_out = String::from_utf8(vm.stdout).unwrap().trim().to_owned();
    let nat_out = String::from_utf8(nat.stdout).unwrap().trim().to_owned();
    assert!(
        vm_out.contains("\"value\":0"),
        "unexpected VM stdout: {vm_out}"
    );
    assert_eq!(nat_out, vm_out);
}

#[test]
fn stdlib_io_negative_borrow_and_type_checks() {
    let dir = temp_dir("negative");

    let alias_src = r#"
fn main() -> u8 {
    let mut buf = vec_new::<u8>();
    return io_read_file(&mut buf, &buf);
}
"#;
    let alias_file = dir.join("alias.cappu");
    fs::write(&alias_file, alias_src).unwrap();
    let alias_res = Command::new(bin())
        .args(["check", alias_file.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(!alias_res.status.success());
    let alias_err = String::from_utf8_lossy(&alias_res.stderr);
    assert!(
        alias_err.contains("E3006"),
        "expected E3006, got: {alias_err}"
    );

    let type_src = r#"
fn main() -> u8 {
    let nums = vec_new::<u32>();
    return io_write_stdout(&nums);
}
"#;
    let type_file = dir.join("bad_type.cappu");
    fs::write(&type_file, type_src).unwrap();
    let type_res = Command::new(bin())
        .args(["check", type_file.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(!type_res.status.success());
    let type_err = String::from_utf8_lossy(&type_res.stderr);
    assert!(
        type_err.contains("E2001"),
        "expected E2001, got: {type_err}"
    );
}

#[test]
fn stdlib_io_non_ascii_utf8_argv_and_paths_parity() {
    let source = r#"
import std::io as io;
import std::result as result;

fn main() -> u32 {
    if io::arg_count() != 3 { return 10; }
    let mut in_path = vec_new::<u8>();
    match io::arg(0) { Ok(v) => { in_path = v; }, Err(_) => { return 11; } };
    let mut out_path = vec_new::<u8>();
    match io::arg(1) { Ok(v) => { out_path = v; }, Err(_) => { return 12; } };
    let mut dir_path = vec_new::<u8>();
    match io::arg(2) { Ok(v) => { dir_path = v; }, Err(_) => { return 13; } };

    // "测试.txt" is 10 UTF-8 bytes (3 + 3 + 4).
    if vec_len(&in_path) != 10 { return 14; }

    let mut content = vec_new::<u8>();
    match io::read_file(&in_path) {
        Ok(v) => { content = v; },
        Err(_) => { return 20; },
    };
    if vec_len(&content) != 4 { return 21; }

    match io::write_file_owned(&out_path, content) {
        Ok(_) => {},
        Err(_) => { return 22; },
    };

    match io::read_file(&dir_path) {
        Ok(_) => { return 30; },
        Err(err) => {
            if io::error_code(err) != 6 { return 31; }
        },
    };
    return 0;
}
"#;
    let dir = temp_dir("utf8_paths");
    let manifest = write_project(&dir, source);
    let exe = build_native(&manifest, &dir, "utf8_paths");

    let payload = b"ok\r\n";
    fs::write(dir.join("测试.txt"), payload).unwrap();
    fs::create_dir(dir.join("目录_测试")).unwrap();

    let vm = Command::new(bin())
        .current_dir(&dir)
        .args([
            "run",
            manifest.to_str().unwrap(),
            "--fuel",
            "2000000",
            "--",
            "测试.txt",
            "输出_vm_测试.txt",
            "目录_测试",
        ])
        .output()
        .unwrap();
    assert!(
        vm.status.success(),
        "VM failed: stdout={} stderr={}",
        String::from_utf8_lossy(&vm.stdout),
        String::from_utf8_lossy(&vm.stderr)
    );
    assert_eq!(fs::read(dir.join("输出_vm_测试.txt")).unwrap(), payload);

    let nat = Command::new(&exe)
        .current_dir(&dir)
        .args([
            "--fuel",
            "2000000",
            "--",
            "测试.txt",
            "输出_nat_测试.txt",
            "目录_测试",
        ])
        .output()
        .unwrap();
    assert!(
        nat.status.success(),
        "native failed: stdout={} stderr={}",
        String::from_utf8_lossy(&nat.stdout),
        String::from_utf8_lossy(&nat.stderr)
    );
    assert_eq!(fs::read(dir.join("输出_nat_测试.txt")).unwrap(), payload);

    let vm_out = String::from_utf8(vm.stdout).unwrap().trim().to_owned();
    let nat_out = String::from_utf8(nat.stdout).unwrap().trim().to_owned();
    assert!(
        vm_out.contains("\"value\":0"),
        "unexpected VM stdout: {vm_out}"
    );
    assert_eq!(nat_out, vm_out);
}

#[test]
fn stdlib_io_long_path_read_write_and_dir_parity() {
    let source = r#"
import std::io as io;
import std::result as result;

fn push_byte(buf: &mut Vec<u8>, b: u8) -> bool {
    match vec_try_push(buf, b) {
        None => { return true; },
        Some(_) => { return false; },
    };
}

fn main() -> u32 {
    if io::arg_count() != 3 { return 10; }
    let mut in_path = vec_new::<u8>();
    match io::arg(0) { Ok(v) => { in_path = v; }, Err(_) => { return 11; } };
    let mut out_path = vec_new::<u8>();
    match io::arg(1) { Ok(v) => { out_path = v; }, Err(_) => { return 12; } };
    let mut dir_path = vec_new::<u8>();
    match io::arg(2) { Ok(v) => { dir_path = v; }, Err(_) => { return 13; } };

    let mut content = vec_new::<u8>();
    match io::read_file(&in_path) {
        Ok(v) => { content = v; },
        Err(_) => { return 20; },
    };
    if vec_len(&content) != 2 || vec_get_copy(&content, 0) != 79 || vec_get_copy(&content, 1) != 75 {
        return 21;
    }

    match io::write_file_owned(&out_path, content) {
        Ok(_) => {},
        Err(_) => { return 22; },
    };

    let mut dup = vec_new::<u8>();
    let _ = push_byte(&mut dup, 88);
    match io::write_file_owned(&out_path, dup) {
        Ok(_) => { return 23; },
        Err(err) => {
            if io::error_code(err.kind) != 3 { return 24; }
            if vec_len(&err.buffer) != 1 || vec_get_copy(&err.buffer, 0) != 88 { return 25; }
        },
    };

    match io::read_file(&dir_path) {
        Ok(_) => { return 30; },
        Err(err) => {
            if io::error_code(err) != 6 { return 31; }
        },
    };
    let mut probe = vec_new::<u8>();
    let _ = push_byte(&mut probe, 89);
    match io::write_file_owned(&dir_path, probe) {
        Ok(_) => { return 32; },
        Err(err) => {
            if io::error_code(err.kind) != 6 { return 33; }
            if vec_len(&err.buffer) != 1 || vec_get_copy(&err.buffer, 0) != 89 { return 34; }
        },
    };
    return 0;
}
"#;
    let dir = temp_dir("long_path");
    let manifest = write_project(&dir, source);
    let exe = build_native(&manifest, &dir, "long_path");

    // Build an unprefixed absolute directory path exceeding Windows MAX_PATH (260 chars).
    let mut deep = dir.clone();
    for i in 0..8 {
        deep = deep.join(format!("long_segment_{i:02}_0123456789abcdef0123456789"));
    }
    fs::create_dir_all(&deep).unwrap();
    let in_file = deep.join("in.txt");
    let vm_out_file = deep.join("vm_out.txt");
    let nat_out_file = deep.join("nat_out.txt");
    fs::write(&in_file, b"OK").unwrap();

    // Strip any \\?\ prefix so we specifically exercise unprefixed long paths > 260 chars.
    let unprefixed = |p: &Path| {
        let s = p.to_string_lossy().into_owned();
        s.strip_prefix(r"\\?\").unwrap_or(&s).to_owned()
    };
    let in_str = unprefixed(&in_file);
    let vm_out_str = unprefixed(&vm_out_file);
    let nat_out_str = unprefixed(&nat_out_file);
    let dir_str = unprefixed(&deep);
    assert!(
        in_str.len() > 260,
        "expected path > 260 chars, got {}",
        in_str.len()
    );

    let vm = Command::new(bin())
        .args([
            "run",
            manifest.to_str().unwrap(),
            "--fuel",
            "2000000",
            "--",
            &in_str,
            &vm_out_str,
            &dir_str,
        ])
        .output()
        .unwrap();
    assert!(
        vm.status.success(),
        "VM failed: stdout={} stderr={}",
        String::from_utf8_lossy(&vm.stdout),
        String::from_utf8_lossy(&vm.stderr)
    );
    assert_eq!(fs::read(&vm_out_file).unwrap(), b"OK");

    let nat = Command::new(&exe)
        .args(["--fuel", "2000000", "--", &in_str, &nat_out_str, &dir_str])
        .output()
        .unwrap();
    assert!(
        nat.status.success(),
        "native failed: stdout={} stderr={}",
        String::from_utf8_lossy(&nat.stdout),
        String::from_utf8_lossy(&nat.stderr)
    );
    assert_eq!(fs::read(&nat_out_file).unwrap(), b"OK");

    let vm_out = String::from_utf8(vm.stdout).unwrap().trim().to_owned();
    let nat_out = String::from_utf8(nat.stdout).unwrap().trim().to_owned();
    assert!(
        vm_out.contains("\"value\":0"),
        "unexpected VM stdout: {vm_out}"
    );
    assert_eq!(nat_out, vm_out);
}

#[test]
fn stdlib_io_broken_pipe_stdout_and_stderr_parity() {
    let source = r#"
import std::io as io;
import std::result as result;

fn push_byte(buf: &mut Vec<u8>, b: u8) -> bool {
    match vec_try_push(buf, b) {
        None => { return true; },
        Some(_) => { return false; },
    };
}

fn main() -> u32 {
    let mut mode = vec_new::<u8>();
    match io::arg(0) { Ok(v) => { mode = v; }, Err(_) => { return 10; } };
    let mut payload = vec_new::<u8>();
    let _ = push_byte(&mut payload, 65);
    let _ = push_byte(&mut payload, 66);

    if vec_len(&mode) == 1 && vec_get_copy(&mode, 0) == 49 {
        match io::write_stdout_owned(payload) {
            Ok(_) => { return 20; },
            Err(err) => {
                if io::error_code(err.kind) != 7 { return 21; }
                if vec_len(&err.buffer) != 2 || vec_get_copy(&err.buffer, 0) != 65 { return 22; }
                let _ = io::write_stderr(&err.buffer);
                io::set_exit(7);
                return 0;
            },
        };
    }

    match io::write_stderr_owned(payload) {
        Ok(_) => { return 30; },
        Err(err) => {
            if io::error_code(err.kind) != 7 { return 31; }
            if vec_len(&err.buffer) != 2 || vec_get_copy(&err.buffer, 0) != 65 { return 32; }
            let _ = io::write_stdout(&err.buffer);
            io::set_exit(7);
            return 0;
        },
    };
}
"#;
    let dir = temp_dir("broken_pipe");
    let manifest = write_project(&dir, source);
    let exe = build_native(&manifest, &dir, "broken_pipe");

    // Mode "1": stdout is a broken pipe (read end dropped before spawn); stderr receives "AB".
    for is_native in [false, true] {
        let (rx, tx) = std::io::pipe().unwrap();
        drop(rx);
        let mut cmd = if is_native {
            let mut c = Command::new(&exe);
            c.args(["--", "1"]);
            c
        } else {
            let mut c = Command::new(bin());
            c.args(["run", manifest.to_str().unwrap(), "--", "1"]);
            c
        };
        let mut child = cmd
            .stdout(Stdio::from(tx))
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let mut err_bytes = Vec::new();
        child
            .stderr
            .take()
            .unwrap()
            .read_to_end(&mut err_bytes)
            .unwrap();
        let status = child.wait().unwrap();
        assert_eq!(
            status.code(),
            Some(7),
            "broken stdout pipe ({}) exited with {:?}, stderr={:?}",
            if is_native { "native" } else { "vm" },
            status,
            String::from_utf8_lossy(&err_bytes)
        );
        assert_eq!(err_bytes, b"AB");
    }

    // Mode "2": stderr is a broken pipe (read end dropped before spawn); stdout receives "AB{...}".
    for is_native in [false, true] {
        let (rx, tx) = std::io::pipe().unwrap();
        drop(rx);
        let mut cmd = if is_native {
            let mut c = Command::new(&exe);
            c.args(["--", "2"]);
            c
        } else {
            let mut c = Command::new(bin());
            c.args(["run", manifest.to_str().unwrap(), "--", "2"]);
            c
        };
        let mut child = cmd
            .stdout(Stdio::piped())
            .stderr(Stdio::from(tx))
            .spawn()
            .unwrap();
        let mut out_bytes = Vec::new();
        child
            .stdout
            .take()
            .unwrap()
            .read_to_end(&mut out_bytes)
            .unwrap();
        let status = child.wait().unwrap();
        assert_eq!(
            status.code(),
            Some(7),
            "broken stderr pipe ({}) exited with {:?}, stdout={:?}",
            if is_native { "native" } else { "vm" },
            status,
            String::from_utf8_lossy(&out_bytes)
        );
        let out_str = String::from_utf8(out_bytes).unwrap();
        assert!(out_str.starts_with("AB{"), "unexpected stdout: {out_str:?}");
        assert!(
            out_str.contains("\"value\":0"),
            "unexpected stdout JSON: {out_str:?}"
        );
    }
}

#[test]
fn stdlib_io_mkdir_rename_remove_and_atomic_publish_parity() {
    let source = r#"
import std::io as io;
import std::result as result;

fn push_byte(buf: &mut Vec<u8>, b: u8) -> bool {
    match vec_try_push(buf, b) {
        None => { return true; },
        Some(_) => { return false; },
    };
}

fn make_bytes(a: u8, b: u8) -> Vec<u8> {
    let mut v = vec_new::<u8>();
    let _ = push_byte(&mut v, a);
    let _ = push_byte(&mut v, b);
    return v;
}

fn check_bytes(buf: &Vec<u8>, a: u8, b: u8) -> bool {
    return vec_len(buf) == 2 && vec_get_copy(buf, 0) == a && vec_get_copy(buf, 1) == b;
}

fn main() -> u32 {
    if io::arg_count() != 7 { return 10; }
    let mut new_dir = vec_new::<u8>();
    match io::arg(0) { Ok(v) => { new_dir = v; }, Err(_) => { return 11; } };
    let mut missing_child = vec_new::<u8>();
    match io::arg(1) { Ok(v) => { missing_child = v; }, Err(_) => { return 12; } };
    let mut tmp_file = vec_new::<u8>();
    match io::arg(2) { Ok(v) => { tmp_file = v; }, Err(_) => { return 13; } };
    let mut target_file = vec_new::<u8>();
    match io::arg(3) { Ok(v) => { target_file = v; }, Err(_) => { return 14; } };
    let mut stale_tmp = vec_new::<u8>();
    match io::arg(4) { Ok(v) => { stale_tmp = v; }, Err(_) => { return 15; } };
    let mut missing_src = vec_new::<u8>();
    match io::arg(5) { Ok(v) => { missing_src = v; }, Err(_) => { return 16; } };
    let mut long_dir = vec_new::<u8>();
    match io::arg(6) { Ok(v) => { long_dir = v; }, Err(_) => { return 17; } };

    // mkdir: create, duplicate -> AlreadyExists (3), missing parent -> NotFound (1), empty -> InvalidPath (5).
    match io::mkdir(&new_dir) { Ok(_) => {}, Err(_) => { return 20; } };
    match io::mkdir(&new_dir) {
        Ok(_) => { return 21; },
        Err(err) => { if io::error_code(err) != 3 { return 22; } },
    };
    match io::mkdir(&missing_child) {
        Ok(_) => { return 23; },
        Err(err) => { if io::error_code(err) != 1 { return 24; } },
    };
    let empty = vec_new::<u8>();
    match io::mkdir(&empty) {
        Ok(_) => { return 25; },
        Err(err) => { if io::error_code(err) != 5 { return 26; } },
    };

    // Atomic publish: create target, then atomically replace target.
    match io::write_file_atomic_owned(&tmp_file, &target_file, make_bytes(65, 66)) {
        Ok(_) => {},
        Err(_) => { return 30; },
    };
    match io::read_file(&target_file) {
        Ok(v) => { if !check_bytes(&v, 65, 66) { return 31; } },
        Err(_) => { return 32; },
    };
    match io::write_file_atomic_owned(&tmp_file, &target_file, make_bytes(88, 89)) {
        Ok(_) => {},
        Err(_) => { return 33; },
    };
    match io::read_file(&target_file) {
        Ok(v) => { if !check_bytes(&v, 88, 89) { return 34; } },
        Err(_) => { return 35; },
    };

    // Atomic publish onto an existing directory fails with IsDirectory (6),
    // removes tmp_file, and returns the owned buffer intact.
    match io::write_file_atomic_owned(&tmp_file, &new_dir, make_bytes(11, 22)) {
        Ok(_) => { return 40; },
        Err(err) => {
            if io::error_code(err.kind) != 6 { return 41; }
            if !check_bytes(&err.buffer, 11, 22) { return 42; }
        },
    };
    match io::read_file(&tmp_file) {
        Ok(_) => { return 43; },
        Err(err) => { if io::error_code(err) != 1 { return 44; } },
    };

    // Atomic publish when tmp_path already exists fails with AlreadyExists (3),
    // leaves target_file untouched, and returns the owned buffer intact.
    match io::write_file_atomic_owned(&stale_tmp, &target_file, make_bytes(33, 44)) {
        Ok(_) => { return 50; },
        Err(err) => {
            if io::error_code(err.kind) != 3 { return 51; }
            if !check_bytes(&err.buffer, 33, 44) { return 52; }
        },
    };
    match io::read_file(&target_file) {
        Ok(v) => { if !check_bytes(&v, 88, 89) { return 53; } },
        Err(_) => { return 54; },
    };

    // rename with missing source returns NotFound (1) even when destination is a directory.
    match io::rename(&missing_src, &new_dir) {
        Ok(_) => { return 60; },
        Err(err) => { if io::error_code(err) != 1 { return 61; } },
    };

    // remove_file on directory -> IsDirectory (6); on file -> Ok, second time -> NotFound (1).
    match io::remove_file(&new_dir) {
        Ok(_) => { return 70; },
        Err(err) => { if io::error_code(err) != 6 { return 71; } },
    };
    match io::remove_file(&target_file) { Ok(_) => {}, Err(_) => { return 72; } };
    match io::remove_file(&target_file) {
        Ok(_) => { return 73; },
        Err(err) => { if io::error_code(err) != 1 { return 74; } },
    };

    // Long path mkdir (>260 chars on Windows).
    match io::mkdir(&long_dir) { Ok(_) => {}, Err(_) => { return 80; } };
    return 0;
}
"#;
    let dir = temp_dir("fs_publish");
    let manifest = write_project(&dir, source);
    let exe = build_native(&manifest, &dir, "fs_publish");

    let unprefixed = |p: &Path| {
        let s = p.to_string_lossy().into_owned();
        s.strip_prefix(r"\\?\").unwrap_or(&s).to_owned()
    };

    let mut outs = Vec::new();
    for (tag, is_native) in [("vm", false), ("nat", true)] {
        let run_dir = dir.join(tag);
        fs::create_dir(&run_dir).unwrap();
        let new_dir = run_dir.join("发布目录_测试");
        let missing_child = run_dir.join("no_parent").join("child");
        let tmp_file = new_dir.join("产物_测试.tmp");
        let target_file = new_dir.join("产物_测试.bin");
        let stale_tmp = run_dir.join("stale.tmp");
        fs::write(&stale_tmp, b"keep").unwrap();
        let missing_src = run_dir.join("no_such_src.tmp");

        let mut deep = run_dir.clone();
        for i in 0..8 {
            deep = deep.join(format!("fs_seg_{i:02}_0123456789abcdef0123456789"));
        }
        fs::create_dir_all(&deep).unwrap();
        let long_dir = deep.join("leaf_dir");
        let long_dir_str = unprefixed(&long_dir);
        assert!(long_dir_str.len() > 260);

        let args = [
            unprefixed(&new_dir),
            unprefixed(&missing_child),
            unprefixed(&tmp_file),
            unprefixed(&target_file),
            unprefixed(&stale_tmp),
            unprefixed(&missing_src),
            long_dir_str,
        ];
        let output = if is_native {
            Command::new(&exe)
                .args(["--fuel", "2000000", "--"])
                .args(&args)
                .output()
                .unwrap()
        } else {
            Command::new(bin())
                .args(["run", manifest.to_str().unwrap(), "--fuel", "2000000", "--"])
                .args(&args)
                .output()
                .unwrap()
        };
        assert!(
            output.status.success(),
            "{tag} failed: stdout={} stderr={}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
        assert!(new_dir.is_dir());
        assert!(!tmp_file.exists());
        assert!(!target_file.exists());
        assert!(long_dir.is_dir());
        let stdout = String::from_utf8(output.stdout).unwrap().trim().to_owned();
        assert!(stdout.contains("\"value\":0"), "{tag} stdout: {stdout}");
        outs.push(stdout);
    }
    assert_eq!(outs[0], outs[1], "VM and C11 stdout must match");

    // Negative check: region-backed vector rejected by io_mkdir / io_rename / io_remove_file (E0002).
    let region_src = r#"
fn main() -> u8 {
    let a = arena_new();
    let p = vec_new_in::<u8>(arena_handle(&a));
    return io_mkdir(&p);
}
"#;
    let region_file = dir.join("region_mkdir.cappu");
    fs::write(&region_file, region_src).unwrap();
    let res = Command::new(bin())
        .args(["check", region_file.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(!res.status.success());
    let err = String::from_utf8_lossy(&res.stderr);
    assert!(err.contains("E0002"), "expected E0002, got: {err}");
}

//! P0 stdlib::bytes — append-only `Bytes` buffer and small byte-output helpers
//! (RFC #120 P0): decimal/hex integer formatting, byte escaping, JSON fragments,
//! and transactional OOM rollback on both interpreter and C11 native backend.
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

fn run_parity_bytes(main_source: &str, label: &str, heap_budget: Option<usize>) -> Vec<u8> {
    let manifest = project(main_source, label);
    let dir = manifest.parent().unwrap();
    let vm_out = dir.join("vm.bin");
    let nat_out = dir.join("nat.bin");

    let mut vm_cmd = Command::new(cappu());
    vm_cmd
        .arg("run")
        .arg(&manifest)
        .arg("--output")
        .arg(&vm_out);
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
    let vm_stdout = String::from_utf8(vm_res.stdout).unwrap();
    let vm_bytes = fs::read(&vm_out).unwrap();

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
    nat_cmd.arg("--output").arg(&nat_out);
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
    assert_eq!(
        String::from_utf8(nat_res.stdout).unwrap().trim(),
        vm_stdout.trim()
    );
    let nat_bytes = fs::read(&nat_out).unwrap();
    assert_eq!(vm_bytes, nat_bytes, "VM and C11 output bytes must match");
    vm_bytes
}

#[test]
fn stdlib_bytes_buffer_operations_and_slice_interop() {
    let source = r#"
import std::bytes as bytes;

fn main() -> u32 {
    let mut a = bytes::new();
    if !bytes::is_empty(&a) || bytes::len(&a) != 0 { return 1; }
    match bytes::get(&a, 0) { Some(_) => { return 2; }, None => {} };

    if !bytes::push_byte(&mut a, b'A') || !bytes::push_byte(&mut a, b'B') { return 3; }
    let mut raw = vec_new::<u8>();
    match vec_try_push(&mut raw, b'C') { Some(_) => { return 4; }, None => {} };
    match vec_try_push(&mut raw, b'D') { Some(_) => { return 5; }, None => {} };
    if !bytes::push_slice(&mut a, vec_as_slice(&raw)) { return 6; }

    let mut b = bytes::new();
    if !bytes::push_range(&mut b, &a, 1, 3) { return 7; }
    // Invalid range must fail cleanly without mutating b.
    if bytes::push_range(&mut b, &a, 3, 2) || bytes::push_range(&mut b, &a, 0, 9) { return 8; }
    if !bytes::push_bytes(&mut a, &b) { return 9; }

    if bytes::len(&a) != 6 || bytes::get_copy(&a, 0) != b'A' || bytes::get_copy(&a, 5) != b'C' {
        return 10;
    }
    match bytes::get(&a, 4) {
        Some(v) => { if v != b'B' { return 11; } },
        None => { return 12; },
    };

    let copy = bytes::from_vec(bytes::into_vec(a));
    if !bytes::eq_slice(&b, vec_as_slice(bytes::view(&b))) {
        return 13;
    }
    let mut b_copy = bytes::new();
    if !bytes::push_slice(&mut b_copy, vec_as_slice(bytes::view(&b))) { return 14; }
    if !bytes::eq_bytes(&b, &b_copy) { return 15; }
    bytes::clear(&mut b);
    if !bytes::is_empty(&b) || bytes::len(&b) != 0 { return 16; }
    let out = bytes::into_vec(copy);
    if io_write_output(&out) != 0 { return 17; }
    return 0;
}
"#;
    let out = run_parity_bytes(source, "stdlib_bytes_ops", None);
    assert_eq!(out, b"ABCDBC");
}

#[test]
fn stdlib_bytes_decimal_and_hex_formatting_boundaries() {
    let source = r#"
import std::bytes as bytes;

fn main() -> u32 {
    let mut b = bytes::new();
    if !bytes::push_u32_dec(&mut b, 0) || !bytes::push_byte(&mut b, b',') { return 1; }
    if !bytes::push_u32_dec(&mut b, 4294967295) || !bytes::push_byte(&mut b, b',') { return 2; }
    if !bytes::push_usize_dec(&mut b, 18446744073709551615) || !bytes::push_byte(&mut b, b',') { return 3; }
    if !bytes::push_i32_dec(&mut b, 0) || !bytes::push_byte(&mut b, b',') { return 4; }
    if !bytes::push_i32_dec(&mut b, 2147483647) || !bytes::push_byte(&mut b, b',') { return 5; }
    if !bytes::push_i32_dec(&mut b, -1) || !bytes::push_byte(&mut b, b',') { return 6; }
    if !bytes::push_i32_dec(&mut b, -2147483648) || !bytes::push_byte(&mut b, b'|') { return 7; }
    if !bytes::push_u8_hex(&mut b, 0) || !bytes::push_byte(&mut b, b',') { return 8; }
    if !bytes::push_u8_hex(&mut b, 10) || !bytes::push_byte(&mut b, b',') { return 9; }
    if !bytes::push_u8_hex(&mut b, 255) || !bytes::push_byte(&mut b, b',') { return 10; }
    if !bytes::push_u32_hex(&mut b, 0) || !bytes::push_byte(&mut b, b',') { return 11; }
    if !bytes::push_u32_hex(&mut b, 3735928559) || !bytes::push_byte(&mut b, b',') { return 12; }
    if !bytes::push_usize_hex(&mut b, 4294967296) || !bytes::push_byte(&mut b, b',') { return 13; }
    if !bytes::push_usize_hex_padded(&mut b, 255, 4) || !bytes::push_byte(&mut b, b',') { return 14; }
    if !bytes::push_usize_hex_padded(&mut b, 255, 0) { return 15; }

    let out = bytes::into_vec(b);
    if io_write_output(&out) != 0 { return 16; }
    return 0;
}
"#;
    let out = run_parity_bytes(source, "stdlib_bytes_fmt", None);
    assert_eq!(
        String::from_utf8(out).unwrap(),
        "0,4294967295,18446744073709551615,0,2147483647,-1,-2147483648|00,0a,ff,0,deadbeef,100000000,00ff,ff"
    );
}

#[test]
fn stdlib_bytes_escaping_and_json_fragments() {
    let source = r#"
import std::bytes as bytes;

fn main() -> u32 {
    let mut b = bytes::new();
    // Escaped bytes
    if !bytes::push_escaped_byte(&mut b, b'a')
        || !bytes::push_escaped_byte(&mut b, b'\\')
        || !bytes::push_escaped_byte(&mut b, b'"')
        || !bytes::push_escaped_byte(&mut b, b'\'')
        || !bytes::push_escaped_byte(&mut b, b'\n')
        || !bytes::push_escaped_byte(&mut b, b'\r')
        || !bytes::push_escaped_byte(&mut b, b'\t')
        || !bytes::push_escaped_byte(&mut b, b'\0')
        || !bytes::push_escaped_byte(&mut b, b'?')
        || !bytes::push_escaped_byte(&mut b, 1)
        || !bytes::push_escaped_byte(&mut b, 255)
        || !bytes::push_byte(&mut b, b'|')
    {
        return 1;
    }

    // JSON fragments
    let mut raw = bytes::new();
    if !bytes::push_byte(&mut raw, b'h')
        || !bytes::push_byte(&mut raw, b'"')
        || !bytes::push_byte(&mut raw, b'\\')
        || !bytes::push_byte(&mut raw, 8)
        || !bytes::push_byte(&mut raw, 12)
        || !bytes::push_byte(&mut raw, b'\n')
        || !bytes::push_byte(&mut raw, b'\r')
        || !bytes::push_byte(&mut raw, b'\t')
        || !bytes::push_byte(&mut raw, 0)
        || !bytes::push_byte(&mut raw, 31)
    {
        return 2;
    }
    if !bytes::push_json_bytes(&mut b, &raw)
        || !bytes::push_byte(&mut b, b',')
        || !bytes::push_json_bool(&mut b, true)
        || !bytes::push_byte(&mut b, b',')
        || !bytes::push_json_bool(&mut b, false)
        || !bytes::push_byte(&mut b, b',')
        || !bytes::push_json_i32(&mut b, -42)
    {
        return 3;
    }

    let out = bytes::into_vec(b);
    if io_write_output(&out) != 0 { return 4; }
    return 0;
}
"#;
    let out = run_parity_bytes(source, "stdlib_bytes_json", None);
    assert_eq!(
        String::from_utf8(out).unwrap(),
        r#"a\\\"\'\n\r\t\000\077\001\377|"h\"\\\b\f\n\r\t\u0000\u001f",true,false,-42"#
    );
}

#[test]
fn stdlib_bytes_c11_escape_roundtrips_all_256_bytes_with_neighbors() {
    let source = r#"
import std::bytes as bytes;

fn main() -> u32 {
    let mut b = bytes::new();
    // Adjacent octal/hex ambiguity cases: [0x01, '1'], [0x01, 'a'], [0x00, '7'], "??=", "??/".
    if !bytes::push_escaped_byte(&mut b, 1) || !bytes::push_escaped_byte(&mut b, b'1')
        || !bytes::push_escaped_byte(&mut b, 1) || !bytes::push_escaped_byte(&mut b, b'a')
        || !bytes::push_escaped_byte(&mut b, 0) || !bytes::push_escaped_byte(&mut b, b'7')
        || !bytes::push_escaped_byte(&mut b, b'?') || !bytes::push_escaped_byte(&mut b, b'?')
        || !bytes::push_escaped_byte(&mut b, b'=')
        || !bytes::push_escaped_byte(&mut b, b'?') || !bytes::push_escaped_byte(&mut b, b'?')
        || !bytes::push_escaped_byte(&mut b, b'/')
    {
        return 1;
    }
    // All 256 byte values each followed by '7' and 'a'.
    let mut i = 0u32;
    while i < 256 {
        if !bytes::push_escaped_byte(&mut b, i as u8)
            || !bytes::push_escaped_byte(&mut b, b'7')
            || !bytes::push_escaped_byte(&mut b, b'a')
        {
            return 2;
        }
        i = i + 1;
    }
    let out = bytes::into_vec(b);
    if io_write_output(&out) != 0 { return 3; }
    return 0;
}
"#;
    let escaped = run_parity_bytes(source, "stdlib_bytes_c11_roundtrip", None);
    let escaped_str = String::from_utf8(escaped).unwrap();
    let mut expected: Vec<u8> = vec![
        1, b'1', 1, b'a', 0, b'7', b'?', b'?', b'=', b'?', b'?', b'/',
    ];
    for byte in 0u16..256 {
        expected.push(byte as u8);
        expected.push(b'7');
        expected.push(b'a');
    }

    let dir = common::directory("stdlib_bytes_c11_cc");
    let c_name = "roundtrip.c";
    let exe_name = format!("roundtrip{}", std::env::consts::EXE_SUFFIX);
    let bin_name = "decoded.bin";
    let c_path = dir.join(c_name);
    let exe_path = dir.join(&exe_name);
    let bin_path = dir.join(bin_name);
    let c_source = format!(
        "#include <stdio.h>\n\
         int main(int argc, char **argv) {{\n\
             (void)argc;\n\
             static const unsigned char data[] = \"{escaped_str}\";\n\
             FILE *f = fopen(argv[1], \"wb\");\n\
             if (!f) return 2;\n\
             if (fwrite(data, 1, sizeof(data) - 1, f) != sizeof(data) - 1) return 3;\n\
             fclose(f);\n\
             return 0;\n\
         }}\n"
    );
    fs::write(&c_path, c_source).unwrap();
    let cc = std::env::var("CC").unwrap_or_else(|_| "cc".to_string());
    let compiled = Command::new(&cc)
        .current_dir(&dir)
        .args([
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Wtrigraphs",
            "-o",
            &exe_name,
            c_name,
        ])
        .output()
        .unwrap();
    assert!(
        compiled.status.success(),
        "C11 compile failed: stderr={}",
        String::from_utf8_lossy(&compiled.stderr)
    );
    let ran = Command::new(&exe_path)
        .current_dir(&dir)
        .arg(bin_name)
        .output()
        .unwrap();
    assert!(ran.status.success(), "{ran:?}");
    let decoded = fs::read(&bin_path).unwrap();
    assert_eq!(decoded, expected);
}

#[test]
fn stdlib_bytes_oom_rolls_back_multibyte_writes() {
    let source = r#"
import std::bytes as bytes;

fn main() -> u32 {
    let mut b = bytes::new();
    // Initial 1-allocation capacity (first push allocates 1-slot or initial growth).
    if !bytes::push_byte(&mut b, b'O') || !bytes::push_byte(&mut b, b'K') { return 1; }
    let before = bytes::len(&b);
    // Keep appending large numbers until heap budget is hit; the failing call must
    // return false and leave the buffer rolled back to its length before that call.
    let mut hit_oom = false;
    let mut i = 0u32;
    while i < 200 {
        let mark = bytes::len(&b);
        if !bytes::push_usize_dec(&mut b, 18446744073709551615) {
            if bytes::len(&b) != mark { return 2; }
            hit_oom = true;
            i = 200;
        } else {
            i = i + 1;
        }
    }
    if !hit_oom || bytes::len(&b) < before { return 3; }
    if bytes::get_copy(&b, 0) != b'O' || bytes::get_copy(&b, 1) != b'K' { return 4; }
    let out = bytes::into_vec(b);
    if io_write_output(&out) != 0 { return 5; }
    return 0;
}
"#;
    let out = run_parity_bytes(source, "stdlib_bytes_oom", Some(3));
    assert!(out.starts_with(b"OK"));
    assert_eq!((out.len() - 2) % 20, 0, "no half-written 20-digit number");
}

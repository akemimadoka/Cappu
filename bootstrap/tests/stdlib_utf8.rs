//! D066 stage 1 stdlib::utf8 — validation, Unicode scalars, decoding /
//! encoding and the owned `String`, with allocation-failure rollback, on the
//! interpreter and the C11 native backend.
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

/// Each case is (bytes, expected `valid_up_to`); the Cappu side writes one
/// result byte per case, plus 1 / 0 for `is_valid`.
const TABLE: &[(&[u8], u8)] = &[
    (b"", 0),
    (b"abc", 3),
    (b"\xC3\xA9", 2),
    (b"\xE2\x82\xAC", 3),
    (b"\xF0\x9F\x98\x80", 4),
    (b"\x80", 0),
    (b"\xBF", 0),
    (b"\xC0\x80", 0),
    (b"\xC1\xBF", 0),
    (b"\xC2\x80", 2),
    (b"\xDF\xBF", 2),
    (b"\xE0\x80\x80", 0),
    (b"\xE0\x9F\xBF", 0),
    (b"\xE0\xA0\x80", 3),
    (b"\xED\x9F\xBF", 3),
    (b"\xED\xA0\x80", 0),
    (b"\xED\xBF\xBF", 0),
    (b"\xEF\xBF\xBF", 3),
    (b"\xF0\x80\x80\x80", 0),
    (b"\xF0\x8F\xBF\xBF", 0),
    (b"\xF0\x90\x80\x80", 4),
    (b"\xF4\x8F\xBF\xBF", 4),
    (b"\xF4\x90\x80\x80", 0),
    (b"\xF5\x80\x80\x80", 0),
    (b"\xFF", 0),
    (b"\xE2\x82", 0),
    (b"a\xF0\x9F\x98", 1),
    (b"ab\xC3", 2),
    (b"\xC3\x28", 0),
    (b"x\xE2\x28\xA1", 1),
    (b"ok\xFFx", 2),
];

fn literal(bytes: &[u8]) -> String {
    let mut s = String::from("b\"");
    for b in bytes {
        s.push_str(&format!("\\x{b:02X}"));
    }
    s.push('"');
    s
}

#[test]
fn utf8_validation_follows_the_well_formed_byte_table() {
    let mut body = String::new();
    for (bytes, _) in TABLE {
        let lit = literal(bytes);
        body.push_str(&format!(
            "    if !push(&mut out, utf8::valid_up_to({lit}) as u8) || !push(&mut out, if_byte(utf8::is_valid({lit}))) {{ return 1u32; }}\n"
        ));
    }
    let source = format!(
        r#"
import std::utf8 as utf8;

fn push(v: &mut Vec<u8>, b: u8) -> bool {{
    match vec_try_push(v, b) {{ Some(_) => {{ return false; }}, None => {{ return true; }}, }};
}}
fn if_byte(b: bool) -> u8 {{ if b {{ return 1u8; }} return 0u8; }}

fn main() -> u32 {{
    let mut out = vec_new::<u8>();
{body}    if io_write_output(&out) != 0 {{ return 2u32; }}
    return 0u32;
}}
"#
    );
    let out = run_parity_bytes(&source, "stdlib_utf8_table", None);
    let expected: Vec<u8> = TABLE
        .iter()
        .flat_map(|(bytes, n)| [*n, u8::from(*n as usize == bytes.len())])
        .collect();
    assert_eq!(out, expected);
}

#[test]
fn utf8_scalars_decode_encode_and_keep_the_cursor_on_errors() {
    let source = r#"
import std::utf8 as utf8;
import std::result as result;

fn code_at(i: usize) -> u32 {
    if i == 0 { return 36u32; }
    if i == 1 { return 162u32; }
    if i == 2 { return 8364u32; }
    if i == 3 { return 66376u32; }
    return 1114111u32;
}

fn main() -> u32 {
    // Scalar range: surrogates and values above U+10FFFF are rejected.
    match utf8::scalar(55296u32) { Some(_) => { return 1u32; }, None => {}, };
    match utf8::scalar(57343u32) { Some(_) => { return 2u32; }, None => {}, };
    match utf8::scalar(1114112u32) { Some(_) => { return 3u32; }, None => {}, };
    let mut widths = 0usize;
    match utf8::scalar(0u32) { Some(c) => { widths = widths + utf8::scalar_len(c); }, None => { return 4u32; }, };
    match utf8::scalar(2047u32) { Some(c) => { widths = widths + utf8::scalar_len(c); }, None => { return 5u32; }, };
    match utf8::scalar(55295u32) { Some(c) => { widths = widths + utf8::scalar_len(c); }, None => { return 6u32; }, };
    match utf8::scalar(57344u32) { Some(c) => { widths = widths + utf8::scalar_len(c); }, None => { return 7u32; }, };
    match utf8::scalar(1114111u32) { Some(c) => { widths = widths + utf8::scalar_len(c); }, None => { return 8u32; }, };
    if widths != 1 + 2 + 3 + 3 + 4 { return 9u32; }

    // Encode one scalar of every width, then decode the text back.
    let mut s = utf8::new();
    let mut i = 0usize;
    while i < 5 {
        match utf8::scalar(code_at(i)) {
            Some(c) => { if !utf8::push_scalar(&mut s, c) { return 10u32; } },
            None => { return 11u32; },
        };
        i = i + 1;
    }
    if !utf8::eq_slice(&s, b"$\xC2\xA2\xE2\x82\xAC\xF0\x90\x8D\x88\xF4\x8F\xBF\xBF") { return 12u32; }
    let mut at = 0usize; let mut n = 0usize; let mut go = true;
    while go {
        match utf8::next_scalar(utf8::as_bytes(&s), &mut at) {
            Ok(next) => {
                match next {
                    Some(c) => { if n >= 5 || utf8::code(c) != code_at(n) { return 13u32; } n = n + 1; },
                    None => { go = false; },
                };
            },
            Err(_) => { return 14u32; },
        };
    }
    if n != 5 || at != utf8::len(&s) { return 15u32; }

    // Errors leave the cursor where it was: invalid lead, mid-scalar, past the end.
    let raw = b"a\xE2\x82\xACb\xFF";
    let mut cur = 5usize;
    match utf8::next_scalar(raw, &mut cur) { Ok(_) => { return 16u32; }, Err(e) => { if e.at != 5 || cur != 5 { return 17u32; } }, };
    cur = 2usize;
    match utf8::next_scalar(raw, &mut cur) { Ok(_) => { return 18u32; }, Err(e) => { if e.at != 2 || cur != 2 { return 19u32; } }, };
    cur = 9usize;
    match utf8::next_scalar(raw, &mut cur) { Ok(_) => { return 20u32; }, Err(e) => { if e.at != 9 || cur != 9 { return 21u32; } }, };
    cur = 1usize;
    match utf8::next_scalar(raw, &mut cur) {
        Ok(next) => { match next { Some(c) => { if utf8::code(c) != 8364u32 || cur != 4 { return 22u32; } }, None => { return 23u32; }, }; },
        Err(_) => { return 24u32; },
    };
    let out = utf8::into_bytes(s);
    if io_write_output(&out) != 0 { return 25u32; }
    return 0u32;
}
"#;
    let out = run_parity_bytes(source, "stdlib_utf8_scalars", None);
    assert_eq!(out, "$¢€𐍈\u{10FFFF}".as_bytes());
}

#[test]
fn utf8_strings_return_buffers_and_keep_content_on_rejected_edits() {
    let source = r#"
import std::utf8 as utf8;
import std::result as result;

fn bytes_of(s: &[u8]) -> Vec<u8> {
    let mut v = vec_new::<u8>();
    let mut i = 0usize;
    while i < slice_len(s) {
        match vec_try_push(&mut v, *slice_get(s, i)) { Some(_) => { return v; }, None => {}, };
        i = i + 1;
    }
    return v;
}

fn main() -> u32 {
    // Invalid input comes back unchanged inside the error.
    match utf8::from_utf8(bytes_of(b"ok\xFFx")) {
        Ok(_) => { return 1u32; },
        Err(e) => {
            if e.valid_up_to != 2 || vec_len(&e.bytes) != 4 || vec_get_copy(&e.bytes, 2) != 255u8 { return 2u32; }
        },
    };
    match utf8::from_slice(b"\xE2\x82") {
        Ok(_) => { return 3u32; },
        Err(e) => { if e.kind != 1u8 || e.valid_up_to != 0 { return 4u32; } },
    };
    let mut s = utf8::new();
    match utf8::from_utf8(bytes_of(b"h\xC3\xA9")) {
        Ok(t) => { s = t; },
        Err(_) => { return 5u32; },
    };
    match utf8::from_slice(b"\xE2\x82\xAC!") {
        Ok(t) => { if !utf8::push_str(&mut s, &t) { return 6u32; } },
        Err(_) => { return 7u32; },
    };
    if !utf8::eq_slice(&s, b"h\xC3\xA9\xE2\x82\xAC!") || utf8::len(&s) != 7 || utf8::is_empty(&s) { return 8u32; }
    // Truncation must land on a scalar boundary and not past the end.
    if utf8::truncate_at(&mut s, 2) || utf8::truncate_at(&mut s, 5) || utf8::truncate_at(&mut s, 8) { return 9u32; }
    if utf8::len(&s) != 7 { return 10u32; }
    if !utf8::truncate_at(&mut s, 6) || !utf8::eq_slice(&s, b"h\xC3\xA9\xE2\x82\xAC") { return 11u32; }
    if !utf8::truncate_at(&mut s, 3) || !utf8::truncate_at(&mut s, 3) { return 12u32; }
    let mut out = vec_new::<u8>();
    match utf8::from_utf8(utf8::into_bytes(s)) {
        Ok(t) => {
            let mut u = t;
            utf8::clear(&mut u);
            if !utf8::is_empty(&u) { return 13u32; }
            match utf8::from_slice(b"h\xC3\xA9") { Ok(v) => { out = utf8::into_bytes(v); }, Err(_) => { return 14u32; }, };
        },
        Err(_) => { return 15u32; },
    };
    if io_write_output(&out) != 0 { return 16u32; }
    return 0u32;
}
"#;
    let out = run_parity_bytes(source, "stdlib_utf8_strings", None);
    assert_eq!(out, "hé".as_bytes());
}

#[test]
fn utf8_allocation_failures_roll_back_and_report_out_of_memory() {
    // Three allocations (capacity 1, 2, 4) hold "abc"; growing to 8 fails.
    let source = r#"
import std::utf8 as utf8;
import std::result as result;

fn main() -> u32 {
    let mut s = utf8::new();
    match utf8::from_slice(b"abc") { Ok(t) => { s = t; }, Err(_) => { return 1u32; }, };
    match utf8::scalar(128512u32) {
        Some(c) => { if utf8::push_scalar(&mut s, c) { return 2u32; } },
        None => { return 3u32; },
    };
    if !utf8::eq_slice(&s, b"abc") { return 4u32; }
    let mut t = utf8::new();
    match utf8::scalar(8364u32) { Some(c) => { if utf8::push_scalar(&mut t, c) { return 5u32; } }, None => { return 6u32; }, };
    if !utf8::is_empty(&t) { return 7u32; }
    match utf8::from_slice(b"xy") {
        Ok(_) => { return 8u32; },
        Err(e) => { if e.kind != 2u8 || e.valid_up_to != 2 { return 9u32; } },
    };
    let mut u = utf8::new();
    if !utf8::push_str(&mut u, &t) { return 10u32; }
    let one = 120u32;
    match utf8::scalar(one) { Some(c) => { if utf8::push_scalar(&mut u, c) { return 11u32; } }, None => { return 12u32; }, };
    if !utf8::push_str(&mut s, &u) || !utf8::eq_slice(&s, b"abc") { return 13u32; }
    let out = utf8::into_bytes(s);
    if io_write_output(&out) != 0 { return 14u32; }
    return 0u32;
}
"#;
    let out = run_parity_bytes(source, "stdlib_utf8_oom", Some(3));
    assert_eq!(out, b"abc");
}

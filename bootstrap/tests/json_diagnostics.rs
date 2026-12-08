//! End-to-end tests for `cappu check --format json` (Issue #64 T1).

use std::{
    fs,
    path::{Path, PathBuf},
    process::{Command, Output},
    sync::atomic::{AtomicU64, Ordering},
};

static COUNTER: AtomicU64 = AtomicU64::new(0);

struct TempDir {
    path: PathBuf,
}

impl TempDir {
    fn new(tag: &str) -> Self {
        let id = COUNTER.fetch_add(1, Ordering::Relaxed);
        let path = std::env::temp_dir().join(format!(
            "cappu-t1-json-diag-{}-{tag}-{id}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&path);
        fs::create_dir_all(&path).expect("create temp dir");
        Self { path }
    }

    fn write(&self, rel: &str, content: &str) -> PathBuf {
        let full = self.path.join(rel);
        if let Some(parent) = full.parent() {
            fs::create_dir_all(parent).expect("create parent dirs");
        }
        fs::write(&full, content).expect("write fixture");
        full
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.path);
    }
}

fn run_cappu(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_cappu"))
        .args(args)
        .output()
        .expect("run cappu binary")
}

fn run_check_json(path: &Path) -> (i32, String, String) {
    let path_str = path.to_string_lossy();
    let output = run_cappu(&["check", &path_str, "--format", "json"]);
    let code = output.status.code().expect("process exit code");
    let stdout = String::from_utf8(output.stdout).expect("utf-8 stdout");
    let stderr = String::from_utf8(output.stderr).expect("utf-8 stderr");
    (code, stdout, stderr)
}

fn extract_json_string(json: &str, key: &str) -> String {
    let needle = format!("\"{key}\":\"");
    let start = json
        .find(&needle)
        .unwrap_or_else(|| panic!("missing key {key} in {json}"))
        + needle.len();
    let mut out = String::new();
    let mut chars = json[start..].chars();
    while let Some(ch) = chars.next() {
        match ch {
            '"' => return out,
            '\\' => match chars.next().expect("escape char") {
                '"' => out.push('"'),
                '\\' => out.push('\\'),
                'n' => out.push('\n'),
                'r' => out.push('\r'),
                't' => out.push('\t'),
                other => out.push(other),
            },
            other => out.push(other),
        }
    }
    panic!("unterminated JSON string for {key} in {json}");
}

#[test]
fn single_file_ok_and_text_compat() {
    let dir = TempDir::new("single-ok");
    let file = dir.write("ok.cappu", "fn main() -> u32 { return 42u32; }\n");

    let (code, stdout, stderr) = run_check_json(&file);
    assert_eq!(code, 0, "stdout={stdout} stderr={stderr}");
    assert!(stderr.is_empty(), "unexpected stderr: {stderr}");
    assert!(stdout.ends_with('\n'));
    let line = stdout.trim_end();
    assert!(line.contains("\"schema_version\":1"), "{line}");
    assert!(line.contains("\"command\":\"check\""), "{line}");
    assert!(line.contains("\"mode\":\"file\""), "{line}");
    assert!(line.contains("\"status\":\"ok\""), "{line}");
    assert!(line.contains("\"category\":\"ok\""), "{line}");
    assert!(line.contains("\"exit_code\":0"), "{line}");
    assert!(
        line.contains("\"summary\":{\"functions\":1,\"modules\":1}"),
        "{line}"
    );
    assert!(line.contains("\"diagnostics\":[]"), "{line}");

    // Default text mode and explicit --format text remain human-readable.
    let path_str = file.to_string_lossy();
    for args in [
        vec!["check", &*path_str],
        vec!["check", &*path_str, "--format", "text"],
    ] {
        let out = run_cappu(&args);
        assert_eq!(out.status.code(), Some(0));
        let text = String::from_utf8(out.stdout).expect("utf-8");
        assert_eq!(text.trim(), "checked 1 functions");
    }

    // Unknown or duplicate format is rejected with exit code 2.
    let bad = run_cappu(&["check", &path_str, "--format", "xml"]);
    assert_eq!(bad.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&bad.stderr).contains("--format accepts text or json"));

    let dup = run_cappu(&["check", &path_str, "--format", "json", "--format", "text"]);
    assert_eq!(dup.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&dup.stderr).contains("duplicate '--format' option"));
}

#[test]
fn single_file_syntax_type_ownership_and_unsupported_diagnostics() {
    let dir = TempDir::new("single-errors");

    // 1. Syntax error
    let syntax_src = "fn main() { let x = ; }\n";
    let syntax_file = dir.write("syntax.cappu", syntax_src);
    let (code, stdout, stderr) = run_check_json(&syntax_file);
    assert_eq!(code, 1);
    assert!(stderr.is_empty());
    let expected_offset = syntax_src.find(';').unwrap();
    assert!(
        stdout.contains("\"category\":\"invalid_program\""),
        "{stdout}"
    );
    assert!(stdout.contains("\"exit_code\":1"), "{stdout}");
    assert!(stdout.contains("\"code\":\"E0001\""), "{stdout}");
    assert!(
        stdout.contains(&format!(
            "\"byte_start\":{expected_offset},\"byte_end\":null"
        )),
        "{stdout}"
    );

    // 2. Type error
    let type_src = "fn main() -> u32 { return true; }\n";
    let type_file = dir.write("type.cappu", type_src);
    let (code, stdout, stderr) = run_check_json(&type_file);
    assert_eq!(code, 1);
    assert!(stderr.is_empty());
    assert!(
        stdout.contains("\"category\":\"invalid_program\""),
        "{stdout}"
    );
    assert!(stdout.contains("\"code\":\"E2001\""), "{stdout}");

    // 3. Ownership error (linear obligation not discharged)
    let own_src =
        "linear concept Live {}\nclass Ticket {}\nfn take(t: Ticket +Live) {}\nfn main() {}\n";
    let own_file = dir.write("own.cappu", own_src);
    let (code, stdout, stderr) = run_check_json(&own_file);
    assert_eq!(code, 1);
    assert!(stderr.is_empty());
    assert!(
        stdout.contains("\"category\":\"invalid_program\""),
        "{stdout}"
    );
    assert!(stdout.contains("\"code\":\"E2009\""), "{stdout}");

    // 4. Unsupported boundary (exit code 2, category unsupported)
    let unsup_src =
        "linear concept Live {}\nclass Cell { value: u32 }\nfn take(c: Cell +Live) {}\nfn main() {}\n";
    let unsup_file = dir.write("unsup.cappu", unsup_src);
    let (code, stdout, stderr) = run_check_json(&unsup_file);
    assert_eq!(code, 2);
    assert!(stderr.is_empty());
    assert!(stdout.contains("\"category\":\"unsupported\""), "{stdout}");
    assert!(stdout.contains("\"exit_code\":2"), "{stdout}");
    assert!(stdout.contains("\"code\":\"E0002\""), "{stdout}");
}

#[test]
fn utf8_multibyte_crlf_and_spaces_in_path_preserve_exact_byte_offset() {
    let dir = TempDir::new("utf8-crlf");
    // Contains CJK (3 bytes/char), non-BMP emoji (4 bytes), and CRLF (\r\n).
    let source = "// 中文注释 🚀\r\nfn main() -> u32 {\r\n    return true;\r\n}\r\n";
    let file = dir.write("dir with spaces/utf8 test.cappu", source);
    let expected_true_offset = source.find("true").unwrap();

    let (code, stdout, stderr) = run_check_json(&file);
    assert_eq!(code, 1);
    assert!(stderr.is_empty());
    assert!(stdout.contains("\"code\":\"E2001\""), "{stdout}");
    let reported_file = extract_json_string(&stdout, "file");
    assert!(!reported_file.starts_with(r"\\?\"), "{reported_file}");
    assert!(Path::new(&reported_file).is_absolute(), "{reported_file}");
    assert!(Path::new(&reported_file).is_file(), "{reported_file}");
    assert!(reported_file.contains("dir with spaces"), "{reported_file}");
    assert!(
        stdout.contains(&format!(
            "\"byte_start\":{expected_true_offset},\"byte_end\":null,\"line\":3"
        )),
        "expected byte_start={expected_true_offset} on line 3 in: {stdout}"
    );
}

#[test]
fn project_check_reports_real_module_file_and_manifest_byte_offsets() {
    let dir = TempDir::new("project");
    let manifest = dir.write(
        "cappu.toml",
        "[modules]\nmain = \"src/main.cappu\"\nhelper = \"src/helper.cappu\"\n",
    );
    dir.write(
        "src/main.cappu",
        "import root::helper;\nfn main() -> u32 { return helper::value(); }\n",
    );
    dir.write(
        "src/helper.cappu",
        "pub fn value() -> u32 { return 7u32; }\n",
    );

    // Valid project
    let (code, stdout, stderr) = run_check_json(&manifest);
    assert_eq!(code, 0, "stdout={stdout} stderr={stderr}");
    assert!(stderr.is_empty());
    assert!(stdout.contains("\"mode\":\"project\""), "{stdout}");
    assert!(
        stdout.contains("\"summary\":{\"functions\":2,\"modules\":2}"),
        "{stdout}"
    );

    // Error in imported module points to real helper.cappu path and exact per-file UTF-8 byte offset.
    let bad_helper = "// 辅助模块 🚀\r\npub fn value() -> u32 {\r\n    return false;\r\n}\r\n";
    dir.write("src/helper.cappu", bad_helper);
    let expected_offset = bad_helper.find("false").unwrap();
    let (code, stdout, stderr) = run_check_json(&manifest);
    assert_eq!(code, 1);
    assert!(stderr.is_empty());
    assert!(stdout.contains("\"mode\":\"project\""), "{stdout}");
    let helper_file = extract_json_string(&stdout, "file");
    assert!(!helper_file.starts_with(r"\\?\"), "{helper_file}");
    assert!(Path::new(&helper_file).is_absolute(), "{helper_file}");
    assert!(Path::new(&helper_file).is_file(), "{helper_file}");
    assert!(helper_file.ends_with("helper.cappu"), "{helper_file}");
    assert!(stdout.contains("\"code\":\"E2001\""), "{stdout}");
    assert!(
        stdout.contains(&format!(
            "\"byte_start\":{expected_offset},\"byte_end\":null,\"line\":3"
        )),
        "expected byte_start={expected_offset} line=3 in: {stdout}"
    );

    // Manifest error on line 3 reports exact UTF-8 byte offset inside cappu.toml.
    let bad_manifest_src = "[modules]\r\nmain = \"src/main.cappu\"\r\n  bad_entry\r\n";
    let bad_manifest = dir.write("bad/cappu.toml", bad_manifest_src);
    let expected_manifest_offset = bad_manifest_src.find("bad_entry").unwrap();
    let (code, stdout, stderr) = run_check_json(&bad_manifest);
    assert_eq!(code, 1);
    assert!(stderr.is_empty());
    let manifest_file = extract_json_string(&stdout, "file");
    assert!(!manifest_file.starts_with(r"\\?\"), "{manifest_file}");
    assert!(Path::new(&manifest_file).is_absolute(), "{manifest_file}");
    assert!(Path::new(&manifest_file).is_file(), "{manifest_file}");
    assert!(manifest_file.ends_with("cappu.toml"), "{manifest_file}");
    assert!(stdout.contains("\"code\":\"E1010\""), "{stdout}");
    assert!(
        stdout.contains(&format!(
            "\"byte_start\":{expected_manifest_offset},\"byte_end\":null,\"line\":3,\"column\":3"
        )),
        "expected manifest byte_start={expected_manifest_offset} in: {stdout}"
    );

    // Empty project manifest still keeps a span (non-Build E1010) instead of dropping it.
    let empty_manifest = dir.write("empty/cappu.toml", "");
    let (code, stdout, stderr) = run_check_json(&empty_manifest);
    assert_eq!(code, 1);
    assert!(stderr.is_empty());
    assert!(stdout.contains("\"code\":\"E1010\""), "{stdout}");
    assert!(
        stdout.contains("\"span\":{\"byte_start\":0,\"byte_end\":null,\"line\":1,\"column\":1}"),
        "{stdout}"
    );
}

#[test]
fn missing_files_report_structured_io_and_build_errors() {
    let dir = TempDir::new("missing");

    // Missing single file -> category "io", code "E5002", exit 4, span null
    let missing_file = dir.path.join("does_not_exist.cappu");
    let (code, stdout, stderr) = run_check_json(&missing_file);
    assert_eq!(code, 4, "stdout={stdout} stderr={stderr}");
    assert!(stderr.is_empty());
    assert!(stdout.contains("\"status\":\"error\""), "{stdout}");
    assert!(stdout.contains("\"category\":\"io\""), "{stdout}");
    assert!(stdout.contains("\"exit_code\":4"), "{stdout}");
    assert!(stdout.contains("\"code\":\"E5002\""), "{stdout}");
    assert!(stdout.contains("\"span\":null"), "{stdout}");

    // Missing project manifest -> category "build", code "E5001", exit 4, span null
    let missing_manifest = dir.path.join("missing/cappu.toml");
    let (code, stdout, stderr) = run_check_json(&missing_manifest);
    assert_eq!(code, 4, "stdout={stdout} stderr={stderr}");
    assert!(stderr.is_empty());
    assert!(stdout.contains("\"mode\":\"project\""), "{stdout}");
    assert!(stdout.contains("\"status\":\"error\""), "{stdout}");
    assert!(stdout.contains("\"category\":\"build\""), "{stdout}");
    assert!(stdout.contains("\"exit_code\":4"), "{stdout}");
    assert!(stdout.contains("\"code\":\"E5001\""), "{stdout}");
    assert!(stdout.contains("\"span\":null"), "{stdout}");

    // Existing file with invalid UTF-8 passed as a relative path still canonicalizes `file` (#95).
    let bad_utf8 = dir.path.join("bad-utf8.cappu");
    fs::write(&bad_utf8, [0xffu8]).expect("write invalid utf-8");
    let output = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .current_dir(&dir.path)
        .args(["check", "bad-utf8.cappu", "--format", "json"])
        .output()
        .expect("run cappu on relative bad-utf8");
    assert_eq!(output.status.code(), Some(4));
    assert!(output.stderr.is_empty());
    let stdout = String::from_utf8(output.stdout).expect("utf-8 json stdout");
    assert!(stdout.contains("\"category\":\"io\""), "{stdout}");
    assert!(stdout.contains("\"exit_code\":4"), "{stdout}");
    assert!(stdout.contains("\"code\":\"E5002\""), "{stdout}");
    assert!(stdout.contains("\"span\":null"), "{stdout}");
    let reported_file = extract_json_string(&stdout, "file");
    assert!(!reported_file.starts_with(r"\\?\"), "{reported_file}");
    assert!(Path::new(&reported_file).is_absolute(), "{reported_file}");
    assert_eq!(
        fs::canonicalize(&reported_file).expect("canonical reported"),
        fs::canonicalize(&bad_utf8).expect("canonical fixture"),
    );
}

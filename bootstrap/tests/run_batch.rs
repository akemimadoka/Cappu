//! `cappu run-batch` checks a program once and reports, for every case, the
//! exact exit status, stdout and stderr of the matching `cappu run`.

use std::{
    fs,
    path::{Path, PathBuf},
    process::Command,
    sync::atomic::{AtomicUsize, Ordering},
};

static COUNTER: AtomicUsize = AtomicUsize::new(0);

fn bin() -> &'static str {
    env!("CARGO_BIN_EXE_cappu")
}

fn temp_dir(tag: &str) -> PathBuf {
    let id = COUNTER.fetch_add(1, Ordering::Relaxed);
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../build/tests/run_batch")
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
    let stdlib = stdlib.to_string_lossy().replace('\\', "/");
    let stdlib = stdlib.strip_prefix("//?/").unwrap_or(&stdlib).to_owned();
    fs::write(
        dir.join("cappu.toml"),
        format!("[modules]\nmain = \"main.cappu\"\n\n[dependencies]\nstd = \"{stdlib}\"\n"),
    )
    .unwrap();
    fs::write(dir.join("main.cappu"), source).unwrap();
    dir.join("cappu.toml")
}

type Outcome = (u8, Vec<u8>, Vec<u8>);

fn single(path: &Path, args: &[&str]) -> Outcome {
    let output = Command::new(bin())
        .arg("run")
        .arg(path)
        .args(args)
        .output()
        .unwrap();
    let exit = output.status.code().expect("cappu exited by signal") as u8;
    (exit, output.stdout, output.stderr)
}

/// Parse `CAPPU-BATCH-CASE` records; every stdout byte must belong to one.
fn records(mut stdout: &[u8]) -> Vec<Outcome> {
    let mut out = Vec::new();
    while !stdout.is_empty() {
        let end = stdout
            .iter()
            .position(|&b| b == b'\n')
            .expect("header line");
        let header = std::str::from_utf8(&stdout[..end]).unwrap();
        let fields: Vec<&str> = header.split(' ').collect();
        assert_eq!(fields.len(), 5, "{header}");
        assert_eq!(fields[0], "CAPPU-BATCH-CASE");
        assert_eq!(fields[1].parse::<usize>().unwrap(), out.len(), "{header}");
        let exit: u8 = fields[2].parse().unwrap();
        let (out_len, err_len): (usize, usize) =
            (fields[3].parse().unwrap(), fields[4].parse().unwrap());
        let body = &stdout[end + 1..];
        out.push((
            exit,
            body[..out_len].to_vec(),
            body[out_len..out_len + err_len].to_vec(),
        ));
        stdout = &body[out_len + err_len..];
    }
    out
}

fn batch(dir: &Path, path: &Path, cases: &str) -> Vec<Outcome> {
    let file = dir.join("cases.txt");
    fs::write(&file, cases).unwrap();
    let output = Command::new(bin())
        .arg("run-batch")
        .arg(path)
        .arg(&file)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(0), "{output:?}");
    assert!(output.stderr.is_empty(), "{output:?}");
    records(&output.stdout)
}

/// Every case of a batch equals the separate `cappu run` with the same options.
fn assert_equivalent(dir: &Path, path: &Path, cases: &[&[&str]]) -> Vec<Outcome> {
    let text: String = cases.iter().map(|case| case.join("\t") + "\n").collect();
    let got = batch(dir, path, &text);
    assert_eq!(got.len(), cases.len());
    for (case, got) in cases.iter().zip(&got) {
        let want = single(path, case);
        assert_eq!(
            got,
            &want,
            "case {case:?}: batch {:?} / {:?}, single {:?} / {:?}",
            String::from_utf8_lossy(&got.1),
            String::from_utf8_lossy(&got.2),
            String::from_utf8_lossy(&want.1),
            String::from_utf8_lossy(&want.2),
        );
    }
    got
}

const ECHO: &str = r#"
import std::io as io;
import std::result as result;

fn main() -> u32 {
    let count = io::arg_count();
    if count == 0 {
        return 3;
    }
    match io::arg(0) {
        Ok(a) => { match io::write_stdout_owned(a) { Ok(_) => {}, Err(_) => { return 10; } }; },
        Err(_) => { return 11; },
    };
    if count == 1 {
        return 4;
    }
    match io::arg(1) {
        Ok(a) => { match io::write_stderr_owned(a) { Ok(_) => {}, Err(_) => { return 12; } }; },
        Err(_) => { return 13; },
    };
    io::set_exit(5);
    return 0;
}
"#;

#[test]
fn project_cases_match_separate_runs() {
    let dir = temp_dir("project");
    let manifest = write_project(&dir, ECHO);
    let output = dir.join("written.bin");
    let output = output.to_str().unwrap();
    let got = assert_equivalent(
        &dir,
        &manifest,
        &[
            &[],
            &["--", "hello"],
            &["--", "to-stdout", "to-stderr"],
            &["--fuel", "10", "--", "x"],
            &["--fuel", "abc"],
            &["-o", "x"],
            &["--entry", "missing"],
            &["--output", output, "--", "a", "b"],
            &["--", "again"],
        ],
    );
    // The cases really differ, and program output stays inside its record.
    assert_eq!(
        got[1]
            .1
            .strip_suffix(b"\n")
            .map(|s| s.starts_with(b"hello")),
        Some(true)
    );
    assert!(got[2].2.starts_with(b"to-stderr"));
    assert_ne!(got[3].0, 0);
    assert_eq!(got[4].0, 2);
}

#[test]
fn single_file_events_bindings_and_runtime_errors_match() {
    let dir = temp_dir("single");
    let path = dir.join("observe.cappu");
    fs::write(
        &path,
        "extern fn observe(tag: usize);\nfn main() { observe(1); observe(2); }\n",
    )
    .unwrap();
    let got = assert_equivalent(
        &dir,
        &path,
        &[
            &["--bind", "observe=observe"],
            &[],
            &["--bind", "bad"],
            &["--bind", "observe=observe", "--fuel", "1"],
            &["--bind", "observe=observe"],
        ],
    );
    assert!(
        !got[0].2.is_empty(),
        "observed events are reported on stderr"
    );
}

#[test]
fn compile_failures_and_missing_programs_match() {
    let dir = temp_dir("failures");
    let broken = dir.join("broken.cappu");
    fs::write(&broken, "fn main() { let x = ; }\n").unwrap();
    assert_equivalent(&dir, &broken, &[&[], &["--fuel", "x"], &["--fuel", "5"]]);
    let project = write_project(&dir, "fn main() -> u32 { return missing(); }\n");
    assert_equivalent(&dir, &project, &[&[], &["--entry", "main"]]);
    let absent = dir.join("absent.cappu");
    assert_equivalent(&dir, &absent, &[&[], &["--fuel", "x"]]);
}

#[test]
fn empty_and_unterminated_case_files() {
    let dir = temp_dir("files");
    let manifest = write_project(&dir, ECHO);
    assert!(batch(&dir, &manifest, "").is_empty());
    let got = batch(&dir, &manifest, "--\tlast");
    assert_eq!(got, vec![single(&manifest, &["--", "last"])]);
    let usage = Command::new(bin())
        .args(["run-batch"])
        .arg(&manifest)
        .output()
        .unwrap();
    assert_eq!(usage.status.code(), Some(2));
    let missing = Command::new(bin())
        .arg("run-batch")
        .arg(&manifest)
        .arg(dir.join("no-such-cases.txt"))
        .output()
        .unwrap();
    assert_eq!(missing.status.code(), Some(2));
    assert!(missing.stdout.is_empty());
}

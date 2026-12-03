mod common;

use cappu_bootstrap::compile;
use std::{
    fs,
    path::Path,
    process::{Command, Output},
};

const COPY_FILE: &str = r"
fn main() -> u32 {
    let mut bytes = vec_new::<u8>();
    let input = io_read_input(&mut bytes);
    if input != 0 { return 10 + (input as u32); }
    return io_write_output(&bytes) as u32;
}
";

fn run(binary: &Path, cwd: &Path, arguments: &[&str]) -> Output {
    let output = Command::new(binary)
        .current_dir(cwd)
        .args(arguments)
        .output()
        .unwrap();
    assert!(output.status.success(), "{output:?}");
    output
}

fn exercise(
    source: &str,
    input: Option<&[u8]>,
    arguments: &[&str],
    prefill: Option<&[u8]>,
    result: u32,
    expected: Option<&[u8]>,
) {
    let root = common::directory("file byte io");
    let source_path = root.join("fixture.cappu");
    fs::write(&source_path, source).unwrap();
    let compiler = Path::new(env!("CARGO_BIN_EXE_cappu"));
    let executable = root.join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let build = Command::new(compiler)
        .args([
            "build",
            source_path.to_str().unwrap(),
            "-o",
            executable.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(build.status.success(), "{build:?}");
    let mut outputs = Vec::new();
    for backend in ["vm", "native"] {
        let work = root.join(backend);
        fs::create_dir(&work).unwrap();
        if let Some(bytes) = input {
            fs::write(work.join("input with spaces.bin"), bytes).unwrap();
        }
        let destination = work.join("output with spaces.bin");
        if let Some(bytes) = prefill {
            fs::write(&destination, bytes).unwrap();
        }
        let output = if backend == "vm" {
            run(
                compiler,
                &work,
                &[&["run", source_path.to_str().unwrap()], arguments].concat(),
            )
        } else {
            run(&executable, &work, arguments)
        };
        assert!(
            String::from_utf8_lossy(&output.stdout).contains(&format!("\"value\":{result},")),
            "{backend} expected value {result}: {output:?}"
        );
        match expected {
            Some(bytes) => assert_eq!(fs::read(&destination).unwrap(), bytes),
            None => assert!(!destination.exists()),
        }
        outputs.push(output);
    }
    assert_eq!(
        String::from_utf8_lossy(&outputs[0].stdout).trim(),
        String::from_utf8_lossy(&outputs[1].stdout).trim()
    );
    assert_eq!(
        String::from_utf8_lossy(&outputs[0].stderr)
            .lines()
            .collect::<Vec<_>>(),
        String::from_utf8_lossy(&outputs[1].stderr)
            .lines()
            .collect::<Vec<_>>()
    );
}

const BOTH: [&str; 4] = [
    "--input",
    "input with spaces.bin",
    "--output",
    "output with spaces.bin",
];

#[test]
fn file_endpoints_transfer_raw_bytes_and_allow_empty_files() {
    for bytes in [&[0, 13, 10, 128, 255][..], &[]] {
        exercise(COPY_FILE, Some(bytes), &BOTH, None, 0, Some(bytes));
    }
}

#[test]
fn file_endpoints_report_missing_input_and_protect_existing_output() {
    exercise(COPY_FILE, None, &BOTH, None, 12, None);
    exercise(COPY_FILE, Some(b"bytes"), &[], None, 11, None);
    exercise(
        COPY_FILE,
        Some(b"bytes"),
        &BOTH,
        Some(b"keep"),
        2,
        Some(b"keep"),
    );
}

#[test]
fn failed_input_reservation_preserves_the_previous_vector() {
    let source = r"
        fn main()->u32 {
            let mut bytes=vec_new::<u8>();
            let _=vec_try_push(&mut bytes,42);
            let status=io_read_input(&mut bytes);
            let write_status=io_write_output(&bytes);
            if write_status!=0 { return 100; }
            return status as u32;
        }
    ";
    exercise(
        source,
        Some(b"new bytes"),
        &[
            BOTH.as_slice(),
            &["--heap-budget", "2", "--trace-heap", "yes"],
        ]
        .concat(),
        None,
        4,
        Some(&[42]),
    );
}

#[test]
fn file_endpoints_require_correct_argument_types() {
    for (source, code) in [
        (
            "fn f(){let v=vec_new::<u8>(); let _=io_read_input(&v);}",
            "E2007",
        ),
        (
            "fn f(){let v=vec_new::<u32>(); let _=io_write_output(&v);}",
            "E2001",
        ),
    ] {
        assert_eq!(compile(source).unwrap_err().code, code);
    }
    for call in [
        "io_set_exit(true)",
        "io_set_exit(256)",
        "io_set_exit(-1)",
        "io_set_exit(7u32)",
        "io_set_exit::<u8>(7)",
        "io_set_exit()",
    ] {
        assert!(compile(&format!("fn main(){{{call};}}")).is_err());
    }
}

#[test]
fn process_status_is_applied_after_normal_cleanup() {
    let source = r"
        class Marker { drop(&mut self) { let _=heap_reserve::<u8>(); } }
        fn main()->u32 { let marker=Marker{}; io_set_exit(3); io_set_exit(7); return 42; }
    ";
    let program = compile(source).unwrap();
    let outcome = program.run("main", Default::default()).unwrap();
    assert_eq!(outcome.exit_status, 7);
    let root = common::directory("process status");
    let input = root.join("status.cappu");
    fs::write(&input, source).unwrap();
    let compiler = Path::new(env!("CARGO_BIN_EXE_cappu"));
    let binary = root.join(format!("status{}", std::env::consts::EXE_SUFFIX));
    let built = Command::new(compiler)
        .args([
            "build",
            input.to_str().unwrap(),
            "-o",
            binary.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(built.status.success(), "{built:?}");
    let vm = Command::new(compiler)
        .args(["run", input.to_str().unwrap(), "--trace-heap", "yes"])
        .output()
        .unwrap();
    let native = Command::new(&binary)
        .args(["--trace-heap", "yes"])
        .output()
        .unwrap();
    for result in [&vm, &native] {
        assert_eq!(result.status.code(), Some(7));
        assert!(String::from_utf8_lossy(&result.stdout).contains("\"value\":42"));
        assert_eq!(
            String::from_utf8_lossy(&result.stderr)
                .lines()
                .collect::<Vec<_>>(),
            ["heap[allocated:1:1]", "heap[released]"]
        );
    }
}

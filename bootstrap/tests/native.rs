//! These are real C11 compilation/execution tests; a missing C compiler is a failure.
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HostOp},
    Category, CheckedProgram,
};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    process::{Command, Output},
};

const PRELUDE: &str = "linear concept Live {} class Ticket {}\nextern fn acquire() -> Option<Ticket +Live>;\nextern fn release(ticket: Ticket ~Live);\n";

fn directory() -> PathBuf {
    common::directory("native tests")
}

fn bindings(ops: &[(&str, HostOp)]) -> BTreeMap<String, HostOp> {
    ops.iter().map(|(name, op)| ((*name).into(), *op)).collect()
}

fn cleanup_bindings() -> BTreeMap<String, HostOp> {
    bindings(&[("acquire", HostOp::Issue), ("release", HostOp::Consume)])
}

fn build(source: &str, config: &BuildConfig) -> (CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let output = directory().join(format!("native program{}", std::env::consts::EXE_SUFFIX));
    let artifact = program
        .build_native("测试 native.cappu", &output, config)
        .unwrap();
    assert!(artifact.c_source.is_file());
    let bytes = fs::read(&artifact.executable).unwrap();
    #[cfg(windows)]
    assert_eq!(&bytes[..2], b"MZ", "must be a native PE executable");
    assert!(!bytes.is_empty());
    (program, artifact.executable)
}

fn execute(executable: &Path, bits: &str) -> Output {
    Command::new(executable)
        .args(["--choices", bits])
        .output()
        .unwrap()
}

fn parity(source: &str, config: &BuildConfig, traces: &[&str]) -> PathBuf {
    let (program, executable) = build(source, config);
    for bits in traces {
        let reference = program
            .run(
                &config.entry,
                Config {
                    bindings: config.bindings.clone(),
                    choices: bits.bytes().map(|b| b == b'1').collect(),
                    ..Config::default()
                },
            )
            .unwrap();
        let actual = execute(&executable, bits);
        assert!(
            actual.status.success(),
            "{}",
            String::from_utf8_lossy(&actual.stderr)
        );
        assert_eq!(
            String::from_utf8(actual.stdout).unwrap().trim(),
            reference.to_json(),
            "trace {bits}"
        );
    }
    executable
}

#[test]
fn p1_cleanup_and_return_are_native_and_match_the_interpreter() {
    parity(
        include_str!("../examples/p1_cleanup.cappu"),
        &BuildConfig {
            bindings: cleanup_bindings(),
            ..BuildConfig::default()
        },
        &["0", "1"],
    );
    parity(
        include_str!("../examples/p1_return.cappu"),
        &BuildConfig {
            bindings: bindings(&[("acquire", HostOp::Issue)]),
            ..BuildConfig::default()
        },
        &["0", "1"],
    );
}

#[test]
fn all_two_issue_traces_and_early_returns_preserve_resources() {
    let source = format!(
        "{PRELUDE}
fn finish(ticket: Ticket ~Live) {{ release(ticket); }}
fn main() -> Option<Ticket +Live> {{
    let first = acquire();
    let second = acquire();
    match first {{
        Some(t) => {{ finish(t); }},
        None => {{}},
    }};
    return second;
}}"
    );
    parity(
        &source,
        &BuildConfig {
            bindings: cleanup_bindings(),
            ..BuildConfig::default()
        },
        &["00", "01", "10", "11"],
    );
}

#[test]
fn nested_options_calls_scopes_shadowing_and_unreachable_code_lower() {
    let source = format!(
        "{PRELUDE}
fn wrap() -> Option<Option<Ticket +Live>> {{ return Some(acquire()); }}
fn main() -> Option<Ticket +Live> {{
    let unit = ();
    {{ let unit = Some(()); match unit {{ Some(u) => {{ u; }}, None => {{}}, }}; }}
    unit; unit;
    let nested = wrap();
    match nested {{
        Some(inner) => {{
            match inner {{
                Some(t) => {{ release(t); return None; }},
                None => {{ return None; }},
            }};
        }},
        None => {{ return None; }},
    }};
    // Type checked, with no runtime or ownership effect after a guaranteed return.
    let unreachable: Option<void> = None;
}}"
    );
    parity(
        &source,
        &BuildConfig {
            bindings: cleanup_bindings(),
            ..BuildConfig::default()
        },
        &["0", "1"],
    );
}

#[test]
fn unit_erasure_preserves_effects_and_left_to_right_arguments() {
    let source = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live;
extern fn release(t: Ticket ~Live);
extern fn noop();
fn pair(a: Ticket ~Live, ignored: void, b: Ticket ~Live) {
    release(a); release(b); ignored;
}
fn result(u: Option<void>) -> Option<Option<void>> { return Some(u); }
fn main() -> Option<Option<void>> {
    pair(issue(), noop(), issue());
    return result(Some(()));
}";
    let executable = parity(
        source,
        &BuildConfig {
            bindings: bindings(&[
                ("issue", HostOp::Issue),
                ("release", HostOp::Consume),
                ("noop", HostOp::Unit),
            ]),
            ..BuildConfig::default()
        },
        &[""],
    );
    let c = fs::read_to_string(executable.with_extension("c")).unwrap();
    assert!(
        c.contains("struct { uint8_t tag; }"),
        "Option<void> has no fake unit payload"
    );
    assert!(c.contains("cp_fn_"), "source calls lower to direct C calls");
}

#[test]
fn source_can_consume_an_input_and_return_a_new_resource() {
    let source = "linear concept A {} linear concept B {} class Ticket {} class Other {}
extern fn issue() -> Ticket +A +B;
extern fn issue_other() -> Other +A;
extern fn release(t: Ticket ~A ~B);
fn replace(old: Ticket ~A ~B) -> Option<Other +A> {
    release(old); return Some(issue_other());
}
fn main() -> Option<Other +A> { return replace(issue()); }";
    parity(
        source,
        &BuildConfig {
            bindings: bindings(&[
                ("issue", HostOp::Issue),
                ("issue_other", HostOp::Issue),
                ("release", HostOp::Consume),
            ]),
            ..BuildConfig::default()
        },
        &[""],
    );
}

#[test]
fn known_none_and_wildcard_arms_typecheck_without_runtime_effects() {
    let source = "class Ticket {}
fn main() -> Option<Option<void>> {
    let none: Option<Ticket> = None;
    match none { Some(t) => { let dead: Option<void> = None; }, None => {}, };
    let some = Some(());
    match some { _ => {}, None => { let dead: Option<void> = None; }, };
    return Some(None);
}";
    parity(source, &BuildConfig::default(), &[""]);
}

#[test]
fn native_runtime_diagnostics_and_fuel_match_the_interpreter() {
    let config = BuildConfig {
        bindings: cleanup_bindings(),
        ..BuildConfig::default()
    };
    let (program, executable) = build(include_str!("../examples/p1_cleanup.cappu"), &config);
    let missing = execute(&executable, "");
    assert_eq!(missing.status.code(), Some(3));
    assert!(String::from_utf8_lossy(&missing.stderr).contains("E4002"));
    for fuel in 0..100 {
        let reference = program.run(
            "main",
            Config {
                bindings: config.bindings.clone(),
                choices: vec![true],
                fuel,
            },
        );
        let actual = Command::new(&executable)
            .args(["--choices", "1", "--fuel", &fuel.to_string()])
            .output()
            .unwrap();
        match reference {
            Ok(result) => {
                assert!(
                    actual.status.success(),
                    "fuel {fuel}: {}",
                    String::from_utf8_lossy(&actual.stderr)
                );
                assert_eq!(
                    String::from_utf8(actual.stdout).unwrap().trim(),
                    result.to_json()
                );
                return;
            }
            Err(error) => {
                assert_eq!(actual.status.code(), Some(3));
                let stderr = String::from_utf8_lossy(&actual.stderr);
                assert!(
                    stderr.contains(&format!(
                        ":{}:{}: error[{}]",
                        error.span.line, error.span.column, error.code
                    )),
                    "{stderr}"
                );
            }
        }
    }
    panic!("fixture should need fewer than 100 execution steps");
}

#[test]
fn native_binary_runs_without_the_source_compiler_or_c_artifact() {
    let (_, executable) = build(
        "fn main() -> Option<void> { return Some(()); }",
        &BuildConfig::default(),
    );
    let isolated = directory();
    let standalone = isolated.join(executable.file_name().unwrap());
    // Both directories are reserved under build/. Move the binary without
    // opening a writable copy immediately before executing it.
    fs::rename(executable, &standalone).unwrap();
    let result = Command::new(standalone)
        .current_dir(isolated)
        .env("PATH", "")
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert!(String::from_utf8_lossy(&result.stdout).contains(r#""Some":null"#));
}

#[test]
fn compiler_failures_preserve_the_existing_binary_and_cleanup_staging() {
    let program = compile("fn main() {}").unwrap();
    let dir = directory();
    let output = dir.join(format!("existing{}", std::env::consts::EXE_SUFFIX));
    fs::write(&output, b"previous executable").unwrap();
    for config in [
        BuildConfig {
            cc: dir.join("missing compiler").into_os_string(),
            ..BuildConfig::default()
        },
        BuildConfig {
            cc_args: vec!["-fsyntax-only".into()],
            ..BuildConfig::default()
        },
        BuildConfig {
            cc_args: vec!["-invalid-cappu-argument".into()],
            ..BuildConfig::default()
        },
    ] {
        let error = program
            .build_native("test.cappu", &output, &config)
            .unwrap_err();
        assert_eq!(error.category, Category::Build);
        assert_eq!(fs::read(&output).unwrap(), b"previous executable");
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 1);
    }
    // A normal successful build replaces a previously existing artifact.
    program
        .build_native("test.cappu", &output, &BuildConfig::default())
        .unwrap();
    assert!(Command::new(&output).output().unwrap().status.success());
}

#[test]
fn cli_builds_custom_entry_emits_c_and_rejects_bad_sources_before_writing() {
    let dir = directory();
    let file = dir.join("input with spaces.cappu");
    let output = dir.join(format!(
        "output with spaces{}",
        std::env::consts::EXE_SUFFIX
    ));
    fs::write(&file, "fn selected() -> Option<void> { return None; }").unwrap();
    let cli = env!("CARGO_BIN_EXE_cappu");
    let emitted = Command::new(cli)
        .arg("emit-c")
        .arg(&file)
        .args(["--entry", "selected"])
        .output()
        .unwrap();
    assert!(emitted.status.success());
    let result = Command::new(cli)
        .arg("build")
        .arg(&file)
        .arg("-o")
        .arg(&output)
        .args(["--entry", "selected", "--cc-arg", "-O0"])
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert!(execute(&output, "").status.success());
    let overwrite = Command::new(cli)
        .arg("build")
        .arg(&file)
        .arg("-o")
        .arg(&file)
        .args(["--entry", "selected"])
        .output()
        .unwrap();
    assert_eq!(overwrite.status.code(), Some(2));
    assert!(fs::read_to_string(&file)
        .unwrap()
        .starts_with("fn selected"));
    for source in [
        include_str!("../examples/p1_leak.cappu"),
        include_str!("../examples/p1_double_consume.cappu"),
    ] {
        fs::write(&file, source).unwrap();
        let bad_output = dir.join("invalid.exe");
        let result = Command::new(cli)
            .arg("build")
            .arg(&file)
            .arg("-o")
            .arg(&bad_output)
            .args(["--bind", "acquire=issue", "--bind", "release=consume"])
            .output()
            .unwrap();
        assert_eq!(result.status.code(), Some(1));
        assert!(!bad_output.exists());
        assert!(!bad_output.with_extension("c").exists());
    }
}

#[test]
fn cli_opt_level_replaces_the_default_optimization() {
    let dir = directory();
    let file = dir.join("opt.cappu");
    fs::write(&file, "fn main() -> Option<void> { return None; }").unwrap();
    // GCC and Clang define __OPTIMIZE__ for every level above 0, so this
    // header rejects any build that still carries the default -O2.
    fs::write(
        dir.join("unoptimized.h"),
        "#ifdef __OPTIMIZE__\n#error optimized build\n#endif\n",
    )
    .unwrap();
    let cli = env!("CARGO_BIN_EXE_cappu");
    let build = |extra: &[&str], output: &Path| {
        Command::new(cli)
            .arg("build")
            .arg(&file)
            .arg("-o")
            .arg(output)
            .args(extra)
            .arg("--cc-arg")
            .arg("-include")
            .arg("--cc-arg")
            // The C compiler runs in the output directory; GCC on Windows
            // rejects the canonical `\\?\` form of the absolute path.
            .arg("unoptimized.h")
            .output()
            .unwrap()
    };
    let exe = |name: &str| dir.join(format!("{name}{}", std::env::consts::EXE_SUFFIX));
    let plain = build(&[], &exe("default"));
    // The C compiler rejects it: a build failure (exit 4), nothing published.
    assert_eq!(plain.status.code(), Some(4));
    assert!(!exe("default").exists());
    let level0 = build(&["--opt-level", "0"], &exe("level0"));
    assert!(
        level0.status.success(),
        "{}",
        String::from_utf8_lossy(&level0.stderr)
    );
    assert!(execute(&exe("level0"), "").status.success());
    let level1 = build(&["--opt-level", "1"], &exe("level1"));
    assert_eq!(level1.status.code(), Some(4));
    assert!(!exe("level1").exists());
    for (args, message) in [
        (&["--opt-level", "4"][..], "--opt-level accepts"),
        (
            &["--opt-level", "1", "--opt-level", "2"][..],
            "duplicate '--opt-level'",
        ),
    ] {
        let result = Command::new(cli)
            .arg("build")
            .arg(&file)
            .arg("-o")
            .arg(exe("rejected"))
            .args(args)
            .output()
            .unwrap();
        assert_eq!(result.status.code(), Some(2));
        assert!(String::from_utf8_lossy(&result.stderr).contains(message));
        assert!(!exe("rejected").exists());
    }
    let run = Command::new(cli)
        .arg("run")
        .arg(&file)
        .args(["--opt-level", "1"])
        .output()
        .unwrap();
    assert_eq!(run.status.code(), Some(2));
}

#[test]
fn native_pipeline_acceptance_covers_all_four_traces() {
    parity(
        include_str!("../examples/native_pipeline.cappu"),
        &BuildConfig {
            bindings: bindings(&[
                ("acquire", HostOp::Issue),
                ("release", HostOp::Consume),
                ("open_session", HostOp::Issue),
                ("close_session", HostOp::Consume),
            ]),
            ..BuildConfig::default()
        },
        &["00", "01", "10", "11"],
    );
}

#[test]
fn copy_reads_snapshot_values_before_later_operands_write() {
    parity(
        include_str!("acceptance/copy_read_evaluation_order.cappu"),
        &BuildConfig::default(),
        &[""],
    );
}

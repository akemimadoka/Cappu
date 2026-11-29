use cappu_bootstrap::{
    compile, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp, Value},
    Category,
};
use std::{
    collections::BTreeMap,
    fs,
    path::PathBuf,
    process::Command,
    sync::atomic::{AtomicUsize, Ordering},
};

fn artifact(source: &str, config: &Config) -> (cappu_bootstrap::CheckedProgram, PathBuf) {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../build/control flow")
        .join(format!(
            "{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
    fs::create_dir_all(&dir).unwrap();
    let path = fs::canonicalize(dir)
        .unwrap()
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let program = compile(source).unwrap();
    program
        .build_native(
            "flow.cappu",
            &path,
            &BuildConfig {
                bindings: config.bindings.clone(),
                ..BuildConfig::default()
            },
        )
        .unwrap();
    (program, path)
}

fn parity(source: &str, config: Config) -> cappu_bootstrap::runtime::Outcome {
    let (program, path) = artifact(source, &config);
    let choices: String = config
        .choices
        .iter()
        .map(|b| if *b { '1' } else { '0' })
        .collect();
    let actual = Command::new(path)
        .args(["--choices", &choices])
        .output()
        .unwrap();
    let expected = program.run("main", config).unwrap();
    assert!(
        actual.status.success(),
        "{}",
        String::from_utf8_lossy(&actual.stderr)
    );
    assert_eq!(
        String::from_utf8(actual.stdout).unwrap().trim(),
        expected.to_json()
    );
    expected
}

fn resource_config(bits: &[bool]) -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        choices: bits.to_vec(),
        ..Config::default()
    }
}

#[test]
fn numeric_loop_and_nested_branches_compute_actual_data() {
    let source = "fn sum(limit: usize) -> usize {
    let mut index: usize = 0; let mut total: usize = 0;
    while index < limit { total = total + index; index = index + 1; }
    if total >= 40 { return total; } else if total == 0 { return 100; } else { return total + 10; }
}
fn main() -> usize { return sum(10) + sum(0) + sum(2); }";
    let result = parity(source, Config::default());
    assert!(result.to_json().contains(r#""value":156"#));
}

#[test]
fn mutable_local_storage_does_not_freeze_the_initial_option_tag() {
    let source = "fn main() -> i32 {
        let mut pending: Option<i32> = None;
        pending = Some(42);
        match pending { Some(value) => { return value; }, None => { return 0; }, }
    }";
    assert!(parity(source, Config::default())
        .to_json()
        .contains(r#""value":42"#));
}

#[test]
fn assignment_checks_mutability_types_and_local_shadowing() {
    for source in [
        "fn main() { let value = 1; value = 2; }",
        "fn main() { let mut value = 1; value = true; }",
        "fn main() { if 1 {} }",
        "fn main() { while 0 {} }",
    ] {
        assert_eq!(
            compile(source).unwrap_err().category,
            Category::InvalidProgram
        );
    }
    let result = parity(
        "fn main() -> i32 {
        let mut value = 1; { let mut value = 20; value = value + 1; }
        value = value + 2; return value;
    }",
        Config::default(),
    );
    assert!(result.to_json().contains(r#""value":3"#));
}

#[test]
fn constant_dead_blocks_are_resolved_but_not_lowered_as_checked_code() {
    let result = parity(
        "fn main() -> i32 {
        while false { let unchecked = None; }
        if !false { return 7; } else { let unchecked = None; }
    }",
        Config::default(),
    );
    assert!(result.to_json().contains(r#""value":7"#));
    assert_eq!(
        compile("fn main() { if false { missing(); } }")
            .unwrap_err()
            .code,
        "E1002"
    );
}

#[test]
fn each_loop_iteration_cleans_its_fresh_optional_resources() {
    let source = "linear concept Live {} class Ticket {}
extern fn issue() -> Option<Ticket +Live>; extern fn release(t: Ticket ~Live);
fn main() -> usize {
    let mut count: usize = 0;
    while count < 3 {
        match issue() { Some(t) => { release(t); }, None => {}, }
        count = count + 1;
    }
    return count;
}";
    let result = parity(source, resource_config(&[true, false, true]));
    assert_eq!(result.consumed, [0, 1]);
    assert_eq!(result.choices_used, 3);
}

#[test]
fn unknown_branches_require_the_same_resource_ownership() {
    let prelude = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(t: Ticket ~Live);";
    let source = format!(
        "{prelude}
fn finish(t: Ticket ~Live, flag: bool) {{ if flag {{ release(t); }} else {{ release(t); }} }}
fn main() {{ finish(issue(), false); }}"
    );
    assert_eq!(parity(&source, resource_config(&[])).consumed, [0]);
    let bad = format!(
        "{prelude}
fn condition() -> bool {{ return true; }}
fn main() {{ let t = issue(); if condition() {{ release(t); }} else {{}} }}"
    );
    assert_eq!(compile(&bad).unwrap_err().code, "E3003");
}

#[test]
fn loop_backedges_cannot_erase_or_consume_an_outer_obligation() {
    let prelude = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(t: Ticket ~Live);";
    let bad = format!("{prelude} fn main() {{ let t = issue(); while true {{ release(t); }} }}");
    assert_eq!(compile(&bad).unwrap_err().code, "E3003");
    let good = format!(
        "{prelude} fn main() {{ let t = issue(); while false {{ release(t); }} release(t); }}"
    );
    assert_eq!(parity(&good, resource_config(&[])).consumed, [0]);
    let returning = format!(
        "{prelude}
fn finish(t: Ticket ~Live) {{ while true {{ release(t); return; }} }}
fn main() {{ finish(issue()); }}"
    );
    assert_eq!(parity(&returning, resource_config(&[])).consumed, [0]);
}

#[test]
fn constant_short_circuit_restores_skipped_or_commits_mandatory_transfers() {
    let prelude = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(t: Ticket ~Live);
fn consume(t: Ticket ~Live) -> bool { release(t); return true; }";
    let skipped =
        format!("{prelude} fn main() {{ let t = issue(); false && consume(t); release(t); }}");
    assert_eq!(parity(&skipped, resource_config(&[])).consumed, [0]);
    let mandatory = format!("{prelude} fn main() {{ let t = issue(); true && consume(t); }}");
    assert_eq!(parity(&mandatory, resource_config(&[])).consumed, [0]);
}

#[test]
fn while_condition_is_evaluated_once_on_each_path_and_never_reuses_moved_inputs() {
    let prelude = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(t: Ticket ~Live);
fn consume(t: Ticket ~Live) -> bool { release(t); return false; }";
    let bad = format!("{prelude} fn main() {{ let t = issue(); while consume(t) {{}} }}");
    assert_eq!(compile(&bad).unwrap_err().code, "E3003");
    let good = format!(
        "{prelude} fn main() -> bool {{
        let t = issue(); while consume(t) {{ return true; }} return false;
    }}"
    );
    let result = parity(&good, resource_config(&[]));
    assert_eq!(result.value, Value::Boolean(false));
    assert_eq!(result.consumed, [0]);
}

#[test]
fn finite_and_infinite_loop_fuel_diagnostics_match_native_execution() {
    let source = "fn main() { let mut n = 0; while n < 2 { n = n + 1; } if n == 2 { (); } }";
    let (program, path) = artifact(source, &Config::default());
    let mut completed = false;
    for fuel in 0..100 {
        let reference = program.run(
            "main",
            Config {
                fuel,
                ..Config::default()
            },
        );
        let actual = Command::new(&path)
            .args(["--fuel", &fuel.to_string()])
            .output()
            .unwrap();
        match reference {
            Ok(outcome) => {
                completed = true;
                assert!(actual.status.success());
                assert_eq!(
                    String::from_utf8(actual.stdout).unwrap().trim(),
                    outcome.to_json()
                );
                break;
            }
            Err(error) => {
                assert_eq!(actual.status.code(), Some(3));
                assert!(String::from_utf8_lossy(&actual.stderr).contains(&format!(
                    ":{}:{}: error[{}]",
                    error.span.line, error.span.column, error.code
                )));
            }
        }
    }
    assert!(
        completed,
        "finite fixture must finish within 100 source steps"
    );
    let (program, path) = artifact("fn main() { while true {} }", &Config::default());
    assert_eq!(
        program
            .run(
                "main",
                Config {
                    fuel: 20,
                    ..Config::default()
                }
            )
            .unwrap_err()
            .code,
        "E4004"
    );
    let result = Command::new(path).args(["--fuel", "20"]).output().unwrap();
    assert_eq!(result.status.code(), Some(3));
    assert!(String::from_utf8_lossy(&result.stderr).contains("E4004"));
}

#[test]
fn new_control_flow_is_an_explicit_coq_profile_boundary() {
    for source in [
        "fn main() { let mut unit = (); unit = (); }",
        "fn main() { if true {} }",
        "fn main() { while false {} }",
    ] {
        assert!(compile(source).is_ok());
        assert_eq!(
            emit_coq(source, &BTreeMap::new()).unwrap_err().category,
            Category::Unsupported
        );
    }
}

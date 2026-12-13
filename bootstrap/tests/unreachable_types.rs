#[path = "common/mutation.rs"]
mod mutation;
use mutation::SourceMutation;

mod common;

use cappu_bootstrap::{
    compile, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp},
    Category,
};
use std::{collections::BTreeMap, fs, process::Command};

const PRELUDE: &str = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(t: Ticket ~Live);
fn consume(t: Ticket ~Live) -> bool { release(t); return true; }";

fn config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}

fn parity(source: &str, config: Config) -> cappu_bootstrap::runtime::Outcome {
    let program = compile(source).unwrap();
    let expected = program.run("main", config.clone()).unwrap();
    let path = common::directory("unreachable type tests")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "unreachable.cappu",
            &path,
            &BuildConfig {
                bindings: config.bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    let output = Command::new(path).output().unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert_eq!(
        String::from_utf8(output.stdout).unwrap().trim(),
        expected.to_json()
    );
    expected
}

fn rejects(source: &str, code: &str) {
    let error = compile(source).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}

#[test]
fn constant_unselected_blocks_and_nonreturning_suffixes_still_have_types() {
    for source in [
        "fn main() -> i32 { return 0; let x: bool = 5; return true; }",
        "fn main() -> i32 { while true {} return true; }",
        "fn main() -> i32 { if false { return true; } return 0; }",
        "fn main() -> i32 { if !false { return 0; } else { return true; } }",
        "fn main() -> i32 { while false { return true; } return 0; }",
        "fn main() { if false { while 7 {} } }",
    ] {
        rejects(source, "E2001");
    }
    rejects("fn main() { if false { let value = None; } }", "E2003");
}

#[test]
fn dead_code_cannot_construct_a_resource_from_an_integer() {
    let source = format!(
        "{PRELUDE}
fn main() -> Ticket +Live {{ let t = issue();
 while false {{ return 7; }}
 if !true {{ let u: Ticket +Live = 3; return u; }}
 return t;
}}"
    );
    rejects(&source, "E2001");
}

#[test]
fn shared_noncopy_reads_are_static_errors_even_on_unreachable_paths() {
    for body in [
        "if false { release(*p); }",
        "while false { release(*p); }",
        "return; release(*p);",
        "false && consume(*p);",
        "let absent: Option<bool> = None; match absent { Some(flag) => { release(*p); }, None => {}, };",
    ] {
        rejects(&format!("{PRELUDE} fn take(p: &Ticket +Live) {{ {body} }}"), "E3005");
    }
    for value in ["p.ticket", "view(p).ticket"] {
        let source = format!(
            "{PRELUDE} type Holder = {{ ticket: Ticket +Live }};
fn view(p:&Holder)->&Holder ensures borrows{{return <- p;}}{{return p;}}
fn take(p:&Holder) {{if false {{release({value});}}}}"
        );
        rejects(&source, "E3005");
    }
    rejects(
        "class Handle {} fn take(p:&Handle){if false {let value=*p;}}",
        "E3005",
    );
    rejects("fn take<T>(p:&T){if false {let value=*p;}}", "E3005");
    assert!(compile("fn read<T:Copy>(p:&T){if false{let value=*p;}}").is_ok());
    let result=parity("fn dead(p:&i32)->i32{if false{let value=*p;}return 3;} fn main()->i32{let x=7;return dead(&x);}",Config::default());
    assert!(result.to_json().contains("\"value\":3"));
}

#[test]
fn impossible_and_shadowed_match_arms_validate_payload_and_return_types() {
    for source in [
        "fn main() -> i32 { let none: Option<i32> = None; match none { Some(value) => { let bad: bool = value; }, None => {}, }; return 0; }",
        "fn main() -> i32 { match Some(()) { Some(u) => {}, None => { return true; }, }; return 0; }",
        "fn main() -> i32 { match Some(()) { _ => {}, Some(u) => { return true; }, }; return 0; }",
    ] { rejects(source, "E2001"); }
    rejects(
        "type Point = { x: i32 }; fn main() { if false { let p = Point { x: 1 }; p.missing; } }",
        "E2008",
    );
}

#[test]
fn short_circuited_operands_are_typed_without_owned_transfers() {
    for prefix in ["false &&", "true ||"] {
        let source = format!(
            "{PRELUDE} fn main() {{ let t = issue(); release(t);
 {prefix} (consume(t) && consume(t)); }}"
        );
        let result = parity(&source, config());
        assert_eq!(result.issued.len(), 1);
        assert_eq!(result.consumed, [0]);
        rejects(
            &format!("fn main() -> bool {{ return {prefix} (1 == true); }}"),
            "E2001",
        );
    }
}

#[test]
fn dead_moves_and_leaks_do_not_create_or_discharge_live_obligations() {
    let source = format!(
        "{PRELUDE}
type Pair = {{ left: Ticket +Live, right: Ticket +Live }};
fn main() -> i32 {{
 let t = issue(); release(t);
 if false {{ release(t); release(t); let pair = Pair {{ left: t, right: t }}; }}
 while false {{ let unconsumed = issue(); }}
 return 7;
 let unconsumed = issue(); let copied = unconsumed; release(unconsumed); release(copied);
}}"
    );
    let result = parity(&source, config());
    assert_eq!(result.issued.len(), 1);
    assert_eq!(result.consumed, [0]);
    rejects(
        &format!("{PRELUDE} fn main() {{ let t = issue(); if false {{ release(t); }} }}"),
        "E3002",
    );
    rejects(
        &format!("{PRELUDE} fn main() {{ let t = issue(); false && consume(t); }}"),
        "E3002",
    );
}

#[test]
fn unreachable_local_contexts_keep_sequential_types_and_lexical_shadowing() {
    rejects("fn main() -> i32 { return 0; let value = 1; { let value = true; value; } let bad: bool = value; }", "E2001");
    rejects(
        "fn main() { if false { let value = 1; value = 2; } }",
        "E2007",
    );
    let result = parity("fn main() -> i32 { return 5; let mut value = 1; value = 2; { let value = true; value; } value; }", Config::default());
    assert!(result.to_json().contains("\"value\":5"));
}

#[test]
fn unreachable_arithmetic_is_not_evaluated_and_private_calls_are_not_constants() {
    let result = parity(
        "fn main() -> bool {
 while false { let divide = 1 / 0; } if false { let overflow = 2147483647 + 1; }
 return false && (1 / 0 == 1);
}",
        Config::default(),
    );
    assert!(result.to_json().contains("\"value\":false"));
    rejects(
        &format!(
            "{PRELUDE} fn always_false() -> bool {{ return false; }}
fn main() {{ let t = issue(); if always_false() {{ release(t); }} else {{}} release(t); }}"
        ),
        "E3003",
    );
    rejects(&format!("{PRELUDE} fn unused(t: Ticket ~Live) {{}} fn main() {{ if false {{ unused(issue()); }} }}"), "E3002");
}

#[test]
fn independent_projection_profiles_check_unreachable_ordinary_types() {
    let invalid = include_str!("coq/unreachable_type_boundary.cappu");
    rejects(invalid, "E2001");
    let bindings = BTreeMap::from([("release".into(), HostOp::Consume)]);
    assert_eq!(
        emit_coq(invalid, &bindings).unwrap_err().category,
        Category::Unsupported
    );

    let valid = "linear concept Live {} class Ticket {} extern fn release(t: Ticket ~Live);
fn clean(t: Ticket ~Live) { release(t); return; release(t); release(t); }
fn main() {}";
    assert!(compile(valid).is_ok());
    assert!(
        emit_coq(valid, &bindings).is_ok(),
        "unreachable ownership transfers must not become live obligations"
    );
    let invalid_ownership = valid.replace_source(
        "release(t); return; release(t); release(t);",
        "let moved = t; release(t);",
    );
    rejects(&invalid_ownership, "E3001");
    assert!(emit_coq(&invalid_ownership, &bindings).is_ok());
}

#[test]
fn cli_rejects_dead_type_errors_before_emitting_any_native_artifact() {
    let dir = common::directory("unreachable diagnostic tests");
    let source = dir.join("bad.cappu");
    for (text, code) in [
        ("fn main() -> i32 { return 0; return true; }", "E2001"),
        (include_str!("acceptance/dead_shared_move.cappu"), "E3005"),
    ] {
        fs::write(&source, text).unwrap();
        for command in ["check", "run", "emit-c", "emit-ir", "build"] {
            let target = dir.join(format!("out{}", std::env::consts::EXE_SUFFIX));
            let mut cmd = Command::new(env!("CARGO_BIN_EXE_cappu"));
            cmd.arg(command).arg(&source);
            if command == "build" {
                cmd.arg("-o").arg(&target);
            }
            let actual = cmd.output().unwrap();
            assert_eq!(actual.status.code(), Some(1), "{command}");
            assert!(String::from_utf8_lossy(&actual.stderr).contains(code));
            assert!(actual.stdout.is_empty());
            assert!(!target.exists() && !target.with_extension("c").exists());
        }
    }
}

//! L89 (§4.1): operator precedence and non-associative comparisons.
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, Value},
    Category, IntTy,
};
use std::process::Command;

/// Grouping is observed through results in the interpreter and native code.
fn parity(source: &str) -> Value {
    let program = compile(source).unwrap();
    let expected = program.run("main", Config::default()).unwrap();
    let binary = common::directory("operator precedence")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("precedence.cappu", &binary, &BuildConfig::default())
        .unwrap();
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8_lossy(&native.stdout).trim(),
        expected.to_json()
    );
    expected.value
}

#[test]
fn binary_operators_group_by_the_precedence_table() {
    // 1 + 2 * 3 = 7; 20 - 5 - 3 = 12 (left); 300 as u8 would trap, so the
    // cast applies to 3 only: 3 as u32 + 4 = 7; 7 % 4 * 2 = 6 (left).
    let value = parity(
        "fn main() -> u32 {
    let a: u32 = 1 + 2 * 3;
    let b: u32 = 20 - 5 - 3;
    let c: u32 = 3u8 as u32 + 4;
    let d: u32 = 7 % 4 * 2;
    return a * 1000000 + b * 10000 + c * 100 + d;
}",
    );
    assert_eq!(value, Value::Integer(7_120_706, IntTy::U32));
    // `||` binds looser than `&&`: true || (false && false) is true.
    let value = parity("fn main() -> bool { let t = true; let f = false; return t || f && f; }");
    assert_eq!(value, Value::Boolean(true));
    // Comparisons bind looser than arithmetic and tighter than `&&`.
    let value = parity("fn main() -> bool { return 1 + 1 < 3 && 2 * 2 == 4; }");
    assert_eq!(value, Value::Boolean(true));
}

#[test]
fn comparisons_and_equalities_do_not_chain_without_parentheses() {
    // Each entry names the operator that must be reported: the second
    // comparison of the chain, at its own position.
    for (expression, second) in [
        ("1 < 2 < 3", "<"),
        ("1 == 1 == true", "=="),
        ("1 < 2 == true", "=="),
        ("true == 1 < 2", "<"),
        ("1 != 2 != false", "!="),
        ("1 <= 2 >= 0", ">="),
        ("1 < 2 && 3 < 4 == true", "=="),
        ("1 + 1 < 3 * 1 >= 0", ">="),
    ] {
        let source = format!("fn main() -> bool {{ return {expression}; }}");
        let Err(error) = compile(&source) else {
            panic!("accepted {expression}");
        };
        assert_eq!(
            error.span.offset,
            source.rfind(second).unwrap(),
            "{expression}: {error:?}"
        );
        assert_eq!(
            (error.category, error.code),
            (Category::InvalidProgram, "E0001"),
            "{expression}: {error:?}"
        );
        assert!(error.message.contains("add parentheses"), "{error:?}");
    }
    for (expression, expected) in [
        ("(1 < 2) == true", true),
        ("true == (1 < 2)", true),
        ("(1 == 1) == (2 == 3)", false),
        ("1 < 2 && 2 < 3", true),
        ("!(1 < 2) == false", true),
    ] {
        let value = parity(&format!("fn main() -> bool {{ return {expression}; }}"));
        assert_eq!(value, Value::Boolean(expected), "{expression}");
    }
}

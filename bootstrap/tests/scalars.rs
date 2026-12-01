mod common;

use cappu_bootstrap::{
    compile, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp, Value},
    Category, IntTy,
};
use std::{collections::BTreeMap, path::PathBuf, process::Command};

fn directory() -> PathBuf {
    common::directory("scalar tests")
}

fn parity(source: &str, expected: Value) {
    let program = compile(source).unwrap();
    let reference = program.run("main", Config::default()).unwrap();
    assert_eq!(reference.value, expected);
    let output = directory().join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("scalar.cappu", &output, &BuildConfig::default())
        .unwrap();
    let actual = Command::new(output).output().unwrap();
    assert!(
        actual.status.success(),
        "{}",
        String::from_utf8_lossy(&actual.stderr)
    );
    assert_eq!(
        String::from_utf8(actual.stdout).unwrap().trim(),
        reference.to_json()
    );
}

fn traps(source: &str) {
    let program = compile(source).unwrap();
    let error = program.run("main", Config::default()).unwrap_err();
    assert_eq!(error.code, "E4010");
    let output = directory().join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("scalar.cappu", &output, &BuildConfig::default())
        .unwrap();
    let actual = Command::new(output).output().unwrap();
    assert_eq!(actual.status.code(), Some(3));
    assert!(String::from_utf8_lossy(&actual.stderr).contains(&format!(
        ":{}:{}: error[E4010]",
        error.span.line, error.span.column
    )));
}

#[test]
fn checked_integer_operations_precedence_and_truncation_are_native() {
    for (expression, value) in [
        ("2 + 3 * 4", 14),
        ("(2 + 3) * 4", 20),
        ("20 - 7 - 3", 10),
        ("-7 / 3", -2),
        ("-7 % 3", -1),
        ("7 % -3", 1),
        ("-2147483648", i32::MIN as i128),
        ("-(2147483648)", i32::MIN as i128),
        ("-(-10)", 10),
    ] {
        parity(
            &format!("fn main() -> i32 {{ return {expression}; }}"),
            Value::Integer(value, IntTy::I32),
        );
    }
}

#[test]
fn unsigned_boundaries_and_context_are_preserved() {
    parity(
        "fn f(x: u32) -> u32 { return 1 + x; } fn main() -> u32 { return f(4294967294); }",
        Value::Integer(u32::MAX as i128, IntTy::U32),
    );
    parity(
        "fn main() -> u32 { let x = 65535u32; return x * x; }",
        Value::Integer(4_294_836_225, IntTy::U32),
    );
    parity(
        &format!("fn main() -> usize {{ return {}usize; }}", usize::MAX),
        Value::Integer(usize::MAX as i128, IntTy::Usize),
    );
    for kind in [IntTy::U8, IntTy::U32, IntTy::Usize] {
        let maximum = kind.bounds().1;
        for (operator, expected) in [("/", maximum / 2), ("%", maximum % 2), ("-", maximum - 1)] {
            let rhs = if operator == "-" { 1 } else { 2 };
            parity(
                &format!("fn main() -> {kind} {{ return {maximum}{kind} {operator} {rhs}; }}"),
                Value::Integer(expected, kind),
            );
        }
    }
}

#[test]
fn comparisons_boolean_precedence_and_copyable_options_work() {
    parity("fn main() -> bool { return 1 < 2 && 2 <= 2 && 3 > 2 && 3 >= 3 && 2 != 3 && !(false || false); }",
        Value::Boolean(true));
    parity(
        "fn main() -> bool { return true || false && false; }",
        Value::Boolean(true),
    );
    parity(
        "fn main() -> Option<u32> { let a: Option<u32> = Some(42); let b = a; a; return b; }",
        Value::Some(Box::new(Value::Integer(42, IntTy::U32))),
    );
}

#[test]
fn integer_failures_are_traps_instead_of_wrapping_or_c_undefined_behavior() {
    for expression in [
        "2147483647 + 1",
        "-2147483648 - 1",
        "50000 * 50000",
        "1 / 0",
        "1 % 0",
        "-2147483648 / -1",
        "-2147483648 % -1",
    ] {
        traps(&format!("fn main() -> i32 {{ return {expression}; }}"));
    }
    traps("fn main() -> i32 { let minimum = -2147483648; return -minimum; }");
    traps("fn main() -> u32 { return 0u32 - 1; }");
    traps("fn main() -> u32 { return 4294967295u32 + 1; }");
    traps("fn main() -> u32 { return 65536u32 * 65536; }");
    traps("fn main() -> u8 { return 255u8 + 1; }");
    traps("fn main() -> u8 { return 255u8 * 255; }");
    for kind in ["u8", "u32", "usize"] {
        for expression in [
            format!("0{kind} - 1"),
            format!("1{kind} / 0"),
            format!("1{kind} % 0"),
        ] {
            traps(&format!("fn main() -> {kind} {{ return {expression}; }}"));
        }
    }
    traps(&format!(
        "fn main() -> usize {{ return {}usize + 1; }}",
        usize::MAX
    ));
    traps(&format!(
        "fn main() -> usize {{ return {}usize * {}usize; }}",
        usize::MAX,
        usize::MAX
    ));
}

#[test]
fn short_circuit_skips_runtime_traps() {
    parity(
        "fn main() -> bool { return false && 1 / 0 == 0; }",
        Value::Boolean(false),
    );
    parity(
        "fn main() -> bool { return true || 1 / 0 == 0; }",
        Value::Boolean(true),
    );
    traps("fn main() -> bool { return true && 1 / 0 == 0; }");
    traps("fn main() -> bool { return false || 1 / 0 == 0; }");
}

#[test]
fn short_circuit_preserves_host_effect_order_and_does_not_consume_conditionally() {
    let prelude = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(t: Ticket ~Live);";
    let bindings = BTreeMap::from([
        ("issue".into(), HostOp::Issue),
        ("release".into(), HostOp::Consume),
    ]);
    let source = format!(
        "{prelude}
fn touch() -> bool {{ let t = issue(); release(t); return true; }}
fn main() -> bool {{ return false && touch(); }}"
    );
    let program = compile(&source).unwrap();
    let expected = program
        .run(
            "main",
            Config {
                bindings: bindings.clone(),
                ..Config::default()
            },
        )
        .unwrap();
    assert!(expected.issued.is_empty());
    let output = directory().join(format!("short circuit{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "short.cappu",
            &output,
            &BuildConfig {
                bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    let actual = Command::new(output).output().unwrap();
    assert!(actual.status.success());
    assert_eq!(
        String::from_utf8(actual.stdout).unwrap().trim(),
        expected.to_json()
    );
    let bad = format!(
        "{prelude}
fn consume(t: Ticket ~Live) -> bool {{ release(t); return true; }}
fn main() {{ let t = issue(); false && consume(t); }}"
    );
    assert_eq!(compile(&bad).unwrap_err().code, "E3002");
}

#[test]
fn operand_types_and_literal_ranges_are_checked_before_execution() {
    for source in [
        "fn main() -> i32 { return 2147483648; }",
        "fn main() -> u32 { return -1u32; }",
        "fn main() -> bool { return 1 && true; }",
        "fn main() -> i32 { return 1u32 + 2i32; }",
        "fn main() -> bool { return true < false; }",
        "fn main() -> u32 { let n = 1u32; return -n; }",
        "fn main() -> u8 { return 256u8; }",
        "fn main() -> u8 { return -1u8; }",
        "fn main() -> u8 { return 42u32; }",
        "fn main() -> u8 { return true as u8; }",
        "fn main() -> bool { return 1u8 as bool; }",
        "fn bad<T>(x:T)->u8 { return x as u8; } fn main() {}",
    ] {
        assert_eq!(
            compile(source).unwrap_err().category,
            Category::InvalidProgram,
            "{source}"
        );
    }
}

#[test]
fn unsigned_literal_negation_does_not_bypass_operand_type_checking_at_zero() {
    for kind in ["u8", "u32", "usize"] {
        for expression in [
            format!("-0{kind}"),
            format!("-(0{kind})"),
            format!("-1{kind}"),
        ] {
            let source = format!("fn main()->{kind}{{return {expression};}}");
            let error = compile(&source).unwrap_err();
            assert_eq!(error.code, "E2005", "{source}: {error:?}");
        }
        let source = format!("fn main(){{if false{{let unused=-0{kind};}}}}");
        assert_eq!(compile(&source).unwrap_err().code, "E2005");
    }
    for (expression, expected) in [
        ("-0i32", 0),
        ("-(0i32)", 0),
        ("-2147483648i32", i32::MIN as i128),
    ] {
        parity(
            &format!("fn main()->i32{{return {expression};}}"),
            Value::Integer(expected, IntTy::I32),
        );
    }
}

#[test]
fn checked_conversions_preserve_mathematical_values_between_integer_kinds() {
    for (source, kind, expected) in [
        ("255u8 as i32", IntTy::I32, 255),
        ("u32_max() as usize", IntTy::Usize, u32::MAX as i128),
        ("255usize as u8", IntTy::U8, 255),
        ("-2147483648 as i32", IntTy::I32, i32::MIN as i128),
        ("2147483647usize as i32", IntTy::I32, i32::MAX as i128),
        ("2 * 5u8 as usize + 1", IntTy::Usize, 11),
        ("(2i32 + 5) as u8 as u32", IntTy::U32, 7),
        ("250u8 + 5", IntTy::U8, 255),
    ] {
        parity(
            &format!("fn u32_max()->u32 {{ return 4294967295; }} fn main()->{kind} {{ return {source}; }}"),
            Value::Integer(expected, kind),
        );
    }
    parity(
        "fn next(p:&mut u8)->u8 { *p=*p+1; return *p; }
         fn main()->usize { let mut p=5u8; let n=next(&mut p) as usize; return n*(p as usize); }",
        Value::Integer(36, IntTy::Usize),
    );
}

#[test]
fn checked_conversions_trap_before_unsigned_or_signed_narrowing() {
    for (source, kind) in [
        ("256 as u8", "u8"),
        ("256usize as u8", "u8"),
        ("-1 as u8", "u8"),
        ("-1 as usize", "usize"),
        ("2147483648u32 as i32", "i32"),
        ("2147483648usize as i32", "i32"),
    ] {
        traps(&format!("fn main()->{kind} {{ return {source}; }}"));
    }
    if usize::BITS > u32::BITS {
        traps("fn main()->u32 { return 4294967296usize as u32; }");
    }
    parity(
        "fn main()->bool { return false && 256 as u8 == 0u8; }",
        Value::Boolean(false),
    );
}

#[test]
fn new_expressions_have_bounded_depth_and_explicit_projection_boundaries() {
    let long = format!(
        "fn main() -> i32 {{ return {}; }}",
        vec!["1"; 4000].join(" + ")
    );
    assert_eq!(compile(&long).unwrap_err().category, Category::Unsupported);
    let casts = format!("fn main()->u8 {{ return 1{}; }}", " as u8".repeat(4000));
    assert_eq!(compile(&casts).unwrap_err().category, Category::Unsupported);
    assert_eq!(
        compile("fn main() -> u32 { return 1u32 +% 2; }")
            .unwrap_err()
            .category,
        Category::Unsupported
    );
    assert_eq!(
        emit_coq("fn main() -> bool { return true; }", &BTreeMap::new())
            .unwrap_err()
            .category,
        Category::Unsupported
    );
}

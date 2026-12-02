//! Fast frontend/interpreter regressions. Deliberately require neither C nor Coq.
use cappu_bootstrap::{
    compile,
    runtime::{Config, HostOp, Value},
    Category, IntTy,
};
use std::collections::BTreeMap;

#[test]
fn scalar_calls_and_short_circuit_execute() {
    let program = compile(
        "fn twice(x:i32)->i32 { return x*2; }
         fn main()->i32 {
             if false && 1/0==0 { return 0; }
             if true || 1/0==0 { return twice(20)+2; }
             return 0;
         }",
    )
    .unwrap();
    assert_eq!(
        program.run("main", Config::default()).unwrap().value,
        Value::Integer(42, IntTy::I32)
    );
}

#[test]
fn optional_resource_cleanup_preserves_both_outcomes() {
    let program = compile(include_str!("../examples/p1_cleanup.cappu")).unwrap();
    for present in [false, true] {
        let outcome = program
            .run(
                "main",
                Config {
                    choices: vec![present],
                    bindings: BTreeMap::from([
                        ("acquire".to_owned(), HostOp::Issue),
                        ("release".to_owned(), HostOp::Consume),
                    ]),
                    ..Config::default()
                },
            )
            .unwrap();
        assert_eq!(outcome.value, Value::Unit);
        assert_eq!(outcome.issued.len(), usize::from(present));
        assert_eq!(outcome.consumed.len(), usize::from(present));
        assert_eq!(outcome.choices_used, 1);
    }
}

#[test]
fn resource_leak_is_a_static_error() {
    let error = compile(include_str!("../examples/p1_leak.cappu")).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram);
    assert_eq!(error.code, "E3002");
}

#[test]
fn unknown_name_is_a_static_error() {
    let error = compile("fn main()->i32 { return missing; }").unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram);
    assert!(error.message.contains("missing"));
}

#[test]
fn checked_arithmetic_traps_in_the_interpreter() {
    let program = compile("fn main()->i32 { return 2147483647+1; }").unwrap();
    let error = program.run("main", Config::default()).unwrap_err();
    assert_eq!(error.category, Category::Runtime);
    assert_eq!(error.code, "E4010");
}

#[test]
fn unsupported_recursion_stays_distinct_from_invalid_programs() {
    let error = compile("fn main()->i32 { return main(); }").unwrap_err();
    assert_eq!(error.category, Category::Unsupported);
}

#[test]
fn f0_compiler_project_still_typechecks() {
    let manifest = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../compiler/cappu.toml");
    cappu_bootstrap::project::compile_project(&manifest).unwrap();
}

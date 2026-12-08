use cappu_bootstrap::{compile, emit_call_coq, emit_coq, runtime::HostOp, Category};
use std::{collections::BTreeMap, path::Path, process::Command};

fn bindings() -> BTreeMap<String, HostOp> {
    BTreeMap::from([
        ("acquire".into(), HostOp::Issue),
        ("release".into(), HostOp::Consume),
    ])
}

#[test]
fn ownership_rejection_does_not_block_independent_projection() {
    let text = include_str!("../examples/p1_double_consume.cappu");
    assert!(compile(text).is_err());
    let coq = emit_coq(text, &bindings()).unwrap();
    assert!(coq.contains("cappu_all_checked"));
    assert!(coq.contains("check_bundle cappu_functions"));
    assert!(!coq.contains("Admitted"));
    assert!(!coq.contains("Trap"));
    assert!(!coq.contains(":= false"));
}

#[test]
fn all_source_functions_are_exported_including_unused_invalid_ones() {
    let text = include_str!("coq/unused_bad_function.cappu");
    assert!(compile(text).is_err());
    let coq = emit_coq(text, &BTreeMap::new()).unwrap();
    assert!(coq.contains("source function: unused"));
    assert!(coq.contains("source function: main"));
    assert!(coq.contains("check UnitT [Live]"));
}

#[test]
fn profile_does_not_equate_m0_multiple_capabilities_with_one_live_token() {
    let text = include_str!("../examples/multiple_capabilities.cappu");
    assert!(compile(text).is_ok());
    let bindings = BTreeMap::from([
        ("reserve".into(), HostOp::Issue),
        ("reclaim".into(), HostOp::Consume),
    ]);
    assert_eq!(
        emit_coq(text, &bindings).unwrap_err().category,
        Category::Unsupported
    );
}

#[test]
fn profile_preserves_modular_signature_boundaries() {
    let text = include_str!("coq/modular_result_boundary.cappu");
    assert_eq!(compile(text).unwrap_err().code, "E3002");
    let error = emit_coq(text, &BTreeMap::new()).unwrap_err();
    assert_eq!(error.category, Category::Unsupported);
    assert!(error.message.contains("modular signature"));
}

#[test]
fn source_projections_do_not_erase_return_case_postconditions() {
    let source = r"
        class Item {}
        fn relay(value: Item) -> Item ensures case Unknown { return value; }
    ";
    assert_eq!(compile(source).unwrap_err().code, "E2016");
    for project in [emit_coq, emit_call_coq] {
        let error = project(source, &BTreeMap::new()).unwrap_err();
        assert_eq!(error.category, Category::Unsupported);
        assert!(error.message.contains("return case postconditions"));
    }
}

#[test]
fn guaranteed_issue_is_not_replaced_with_a_possible_trap() {
    let text = include_str!("coq/certain_issue_boundary.cappu");
    assert!(compile(text).is_ok());
    let error = emit_coq(text, &bindings()).unwrap_err();
    assert_eq!(error.category, Category::Unsupported);
    assert!(error.message.contains("guaranteed-success"));
}

#[test]
fn projection_rejects_distinct_nominal_types_before_erasure() {
    let text = "linear concept Live {} class A {} class B {}
        extern fn acquire() -> Option<A +Live>;
        extern fn release(value: B ~Live);
        fn main() { match acquire() { Some(value) => { release(value); }, None => {}, }; }";
    assert!(compile(text).is_err());
    assert_eq!(
        emit_coq(text, &bindings()).unwrap_err().category,
        Category::Unsupported
    );
}

#[test]
fn projection_expansion_is_bounded() {
    let text = format!("fn main() {{ {} }}", "();".repeat(1200));
    assert!(compile(&text).is_ok());
    let error = emit_coq(&text, &BTreeMap::new()).unwrap_err();
    assert_eq!(error.category, Category::Unsupported);
    assert!(error.message.contains("2048 Coq instructions"));
}

#[test]
fn cli_can_export_a_rejected_program_and_does_not_ignore_run_flags() {
    let exe = env!("CARGO_BIN_EXE_cappu");
    let source = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/p1_double_consume.cappu");
    let output = Command::new(exe)
        .arg("emit-coq")
        .arg(&source)
        .args(["--bind", "acquire=issue", "--bind", "release=consume"])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(String::from_utf8_lossy(&output.stdout).contains("cappu_code_"));
    let output = Command::new(exe)
        .arg("emit-coq")
        .arg(source)
        .args(["--choices", "1"])
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
}

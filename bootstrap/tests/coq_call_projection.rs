use cappu_bootstrap::{compile, emit_call_coq, runtime::HostOp, Category};
use std::{collections::BTreeMap, path::Path, process::Command};

fn bindings() -> BTreeMap<String, HostOp> {
    BTreeMap::from([
        ("strip".into(), HostOp::Consume),
        ("release".into(), HostOp::Consume),
    ])
}

#[test]
fn raw_source_bodies_and_public_signatures_are_exported_before_rust_checking() {
    let source = include_str!("coq_calls/fake_partial.cappu");
    assert!(compile(source).is_err());
    let coq = emit_call_coq(source, &BTreeMap::new()).unwrap();
    assert!(coq.contains("SourceDefinition (Signature 0 [0;1] [1] [0] true) Forward"));
    assert!(coq.contains("check_program cappu_call_program"));
    assert!(!coq.contains("Admitted"));
    assert!(!coq.contains(":= false"));
}

#[test]
fn invalid_capability_partitions_are_exported_before_signature_validation() {
    for (source, signature) in [
        (
            include_str!("coq_calls/gain_signature.cappu"),
            "Signature 0 [0] [0;1] [] true",
        ),
        (
            include_str!("coq_calls/lost_signature.cappu"),
            "Signature 0 [0] [] [] false",
        ),
        (
            include_str!("coq_calls/overlap_signature.cappu"),
            "Signature 0 [0] [0] [0] true",
        ),
        (
            include_str!("coq_calls/duplicate_consumption.cappu"),
            "Signature 0 [0] [] [0;0] true",
        ),
        (
            include_str!("coq_calls/outside_consumption.cappu"),
            "Signature 0 [0] [] [1] true",
        ),
    ] {
        assert!(compile(source).is_err());
        let coq = emit_call_coq(source, &BTreeMap::new()).unwrap();
        assert!(coq.contains(signature), "{coq}");
        assert!(coq.contains("check_source_routes cappu_call_program cappu_route_counts"));
    }
}

#[test]
fn explicit_route_counts_are_preserved_for_independent_coq_checking() {
    for (source, count) in [
        (include_str!("coq_calls/missing_route.cappu"), 0),
        (include_str!("coq_calls/duplicate_route.cappu"), 2),
        (include_str!("coq_calls/consumed_route.cappu"), 1),
    ] {
        assert!(compile(source).is_err());
        let coq = emit_call_coq(source, &BTreeMap::new()).unwrap();
        assert!(coq.contains(&format!("list (option nat) := [(Some {count})]")));
    }
    let source = include_str!("coq_calls/explicit_summary.cappu");
    compile(source).unwrap();
    let coq = emit_call_coq(source, &bindings()).unwrap();
    assert!(coq.contains("Signature 0 [0;1] [1] [0] true"));
    assert!(coq.contains("list (option nat) := [(Some 0);(Some 1);None;None]"));
}

#[test]
fn invalid_primitive_partitions_are_exported_without_granting_authority() {
    let source = include_str!("coq_calls/invalid_primitive_signature.cappu");
    assert!(compile(source).is_err());
    let coq = emit_call_coq(
        source,
        &BTreeMap::from([("invalid".into(), HostOp::Consume)]),
    )
    .unwrap();
    assert!(coq.contains("TrustedDefinition (Signature 0 [0;1] [0;1] [0] true)"));
}

#[test]
fn functions_have_scoped_indices_and_calls_use_declared_summaries() {
    let coq = emit_call_coq(include_str!("coq_calls/partial.cappu"), &bindings()).unwrap();
    assert_eq!(coq.matches("SourceDefinition").count(), 3);
    assert_eq!(coq.matches("TrustedDefinition").count(), 2);
    assert!(coq.contains("CallThen"));
    assert!(coq.contains("TailCall"));
    assert!(coq.contains("source function: cleanup"));
    let forward = emit_call_coq(
        include_str!("coq_calls/forward_reference.cappu"),
        &BTreeMap::from([("release".into(), HostOp::Consume)]),
    )
    .unwrap();
    assert_eq!(forward.matches("(TailCall 0)").count(), 2);
}

#[test]
fn a_missing_consumption_is_not_hidden_by_an_implicit_void_return() {
    let source = include_str!("coq_calls/fake_full.cappu");
    assert_eq!(compile(source).unwrap_err().code, "E3002");
    assert!(emit_call_coq(source, &BTreeMap::new())
        .unwrap()
        .contains("ReturnUnit"));
}

#[test]
fn unsupported_shapes_and_suffixes_are_explicit_profile_boundaries() {
    for source in [
        "linear concept A {} class T {} fn f(t: T +A) -> T +A { return t; (); }",
        "linear concept A {} class T {} fn f(t: T +A) -> T +A { let x = t; return x; }",
        "linear concept A {} class T {} fn f(t: Option<T +A>) -> Option<T +A> { return t; }",
    ] {
        assert_eq!(
            emit_call_coq(source, &BTreeMap::new())
                .unwrap_err()
                .category,
            Category::Unsupported
        );
    }
}

#[test]
fn host_bindings_do_not_silently_grant_new_capabilities_or_ignore_unused_names() {
    let source = include_str!("coq_calls/partial.cappu");
    let mut cfg = bindings();
    cfg.insert("strip".into(), HostOp::Issue);
    assert_eq!(
        emit_call_coq(source, &cfg).unwrap_err().category,
        Category::Unsupported
    );
    cfg = bindings();
    cfg.insert("unknown".into(), HostOp::Consume);
    assert_eq!(
        emit_call_coq(source, &cfg).unwrap_err().category,
        Category::Unsupported
    );
}

#[test]
fn cli_exports_invalid_bodies_and_rejects_non_binding_flags() {
    let source = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/coq_calls/fake_partial.cappu");
    let exe = env!("CARGO_BIN_EXE_cappu");
    let actual = Command::new(exe)
        .arg("emit-coq-calls")
        .arg(&source)
        .output()
        .unwrap();
    assert!(actual.status.success());
    assert!(String::from_utf8(actual.stdout)
        .unwrap()
        .contains("Forward"));
    let actual = Command::new(exe)
        .arg("emit-coq-calls")
        .arg(source)
        .args(["--entry", "wrong"])
        .output()
        .unwrap();
    assert_eq!(actual.status.code(), Some(2));
    assert!(actual.stdout.is_empty());
}

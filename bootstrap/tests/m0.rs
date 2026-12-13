#[path = "common/mutation.rs"]
mod mutation;
use mutation::SourceMutation;

use cappu_bootstrap::{
    compile,
    runtime::{Config, HostOp, Outcome, Value},
    Category,
};
use std::{collections::BTreeMap, path::Path, process::Command};

const PRELUDE: &str = "linear concept Live {}\nclass Ticket {}\nextern fn acquire() -> Option<Ticket +Live>;\nextern fn release(ticket: Ticket ~Live);\n";

fn source(body: &str) -> String {
    format!("{PRELUDE}\nfn main() {{ {body} }}")
}
fn config(bits: &[bool]) -> Config {
    Config {
        bindings: BTreeMap::from([
            ("acquire".to_owned(), HostOp::Issue),
            ("release".to_owned(), HostOp::Consume),
        ]),
        choices: bits.to_vec(),
        ..Config::default()
    }
}
fn execute(source: &str, bits: &[bool]) -> Outcome {
    compile(source).unwrap().run("main", config(bits)).unwrap()
}
fn rejects(source: &str, code: &str) {
    let error = compile(source).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}
fn unsupported(source: &str) {
    let error = compile(source).unwrap_err();
    assert_eq!(error.category, Category::Unsupported, "{error:?}");
}

#[test]
fn p1_cleanup_checks_both_outcomes() {
    let program = compile(include_str!("../examples/p1_cleanup.cappu")).unwrap();
    for bit in [false, true] {
        let result = program.run("main", config(&[bit])).unwrap();
        assert_eq!(result.value, Value::Unit);
        assert_eq!(result.issued.len(), usize::from(bit));
        assert_eq!(result.consumed.len(), usize::from(bit));
        assert_eq!(result.choices_used, 1);
    }
}

#[test]
fn returned_package_transfers_the_obligation() {
    let program = compile(include_str!("../examples/p1_return.cappu")).unwrap();
    let mut cfg = config(&[true]);
    cfg.bindings.remove("release");
    let result = program.run("main", cfg).unwrap();
    assert_eq!(result.value, Value::Some(Box::new(Value::Resource(0))));
    assert!(result.consumed.is_empty());
    assert_eq!(result.issued.len(), 1);
}

#[test]
fn packaged_resource_cannot_be_abandoned() {
    rejects(include_str!("../examples/p1_leak.cappu"), "E3002");
}

#[test]
fn second_consumption_is_a_use_after_move() {
    rejects(include_str!("../examples/p1_double_consume.cappu"), "E3001");
}

#[test]
fn all_capabilities_belong_to_the_same_resource() {
    let program = compile(include_str!("../examples/multiple_capabilities.cappu")).unwrap();
    let cfg = Config {
        bindings: BTreeMap::from([
            ("reserve".into(), HostOp::Issue),
            ("reclaim".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let result = program.run("main", cfg).unwrap();
    assert_eq!(result.issued.len(), 1);
    assert_eq!(
        result.issued[0]
            .capabilities
            .iter()
            .cloned()
            .collect::<Vec<_>>(),
        ["Mapping", "Slot"]
    );
    assert_eq!(result.consumed, [0]);
}

#[test]
fn missing_capability_does_not_match_an_owned_input() {
    let text = "linear concept A {} linear concept B {} class R {}
        extern fn make() -> R +A; extern fn close(r: R ~A ~B);
        fn main() { close(make()); }";
    rejects(text, "E2001");
}

#[test]
fn extra_linear_capability_cannot_be_erased_at_a_call() {
    let text = "linear concept A {} linear concept B {} class R {}
        extern fn make() -> R +A +B; extern fn close(r: R ~A);
        fn main() { close(make()); }";
    rejects(text, "E2001");
}

#[test]
fn discarding_an_expression_or_binding_still_checks_payloads() {
    rejects(&source("acquire();"), "E3002");
    rejects(&source("let _ = acquire();"), "E3002");
    rejects(&source("let nested = Some(acquire());"), "E3002");
}

#[test]
fn a_wildcard_cannot_hide_the_some_payload() {
    rejects(&source("match acquire() { _ => {}, };"), "E3002");
    rejects(
        &source("match acquire() { Some(_) => {}, None => {}, };"),
        "E3002",
    );
}

#[test]
fn moving_into_a_new_binding_invalidates_the_original() {
    rejects(&source("match acquire() { Some(t) => { let moved = t; release(t); release(moved); }, None => {}, };"), "E3001");
}

#[test]
fn branches_must_preserve_one_ownership_state() {
    rejects(
        &source(
            "let other = acquire(); match acquire() {
        Some(t) => { release(t); match other { Some(u) => { release(u); }, None => {}, }; },
        None => {},
    };",
        ),
        "E3003",
    );
}

#[test]
fn absent_arm_is_checked_even_when_running_a_success_trace() {
    rejects(
        &source(
            "let other = acquire(); match acquire() {
        Some(t) => { release(t); match other { Some(u) => { release(u); }, None => {}, }; },
        None => { return; },
    };",
        ),
        "E3002",
    );
}

#[test]
fn owned_parameter_cannot_be_returned_as_if_consumed() {
    rejects(
        "linear concept Live {} class Ticket {}
        fn fake(ticket: Ticket ~Live) -> Ticket +Live { return ticket; }",
        "E3004",
    );
}

#[test]
fn owned_parameter_cannot_be_silently_dropped() {
    rejects(
        "linear concept Live {} class Ticket {} fn fake(ticket: Ticket ~Live) {}",
        "E3002",
    );
}

#[test]
fn owned_forwarding_does_not_implicitly_erase_capabilities() {
    assert!(
        compile("linear concept A {} class R {} fn relay(r: R +A) -> R +A { return r; }").is_ok()
    );
    rejects(
        "linear concept A {} linear concept B {} class R {} fn partial(r: R ~A +B) -> R +B { return r; }",
        "E2001",
    );
    rejects(
        "linear concept A {} class R {} fn optional(r: Option<R +A>) {}",
        "E2009",
    );
}

#[test]
fn nested_package_can_be_cleaned_and_returned() {
    let text = source(
        "let wrapped = Some(acquire()); match wrapped {
        Some(pending) => { match pending { Some(t) => { release(t); }, None => {}, }; },
        None => {},
    };",
    );
    for bit in [false, true] {
        assert_eq!(execute(&text, &[bit]).consumed.len(), usize::from(bit));
    }
}

#[test]
fn known_none_does_not_create_an_impossible_resource() {
    let text = source(
        "let empty: Option<Ticket +Live> = None;
        match empty { None => {}, Some(t) => { release(t); release(t); }, };",
    );
    let result = execute(&text, &[]);
    assert!(result.issued.is_empty());
    assert_eq!(result.choices_used, 0);
}

#[test]
fn unresolved_names_are_rejected_even_in_unreachable_arms() {
    rejects(
        &source(
            "let empty: Option<Ticket +Live> = None;
        match empty { None => {}, Some(t) => { release(unknown); }, };",
        ),
        "E1002",
    );
}

#[test]
fn match_must_cover_reachable_cases() {
    rejects(
        &source("match acquire() { Some(t) => { release(t); }, };"),
        "E2004",
    );
}

#[test]
fn option_payload_types_are_not_erased_when_none_is_known() {
    rejects(
        "class A {} class B {} fn main() {
        let a: Option<A> = None; let b: Option<B> = a;
    }",
        "E2001",
    );
}

#[test]
fn none_needs_a_type_context() {
    rejects("fn main() { let value = None; }", "E2003");
    assert!(compile("fn main() -> Option<void> { return None; }").is_ok());
}

#[test]
fn names_have_kinds_and_duplicate_declarations_are_rejected() {
    rejects("class A {} linear concept A {}", "E1001");
    rejects("linear concept A {} fn f() -> A { return (); }", "E1003");
    rejects("class R {} class A {} extern fn make() -> R +A;", "E1003");
    rejects("class R {} extern fn make() -> R +Missing;", "E1002");
}

#[test]
fn duplicate_capabilities_are_not_multiple_tickets() {
    rejects(
        "linear concept A {} class R {} extern fn close(r: R ~A ~A);",
        "E2002",
    );
}

#[test]
fn recursive_and_unimplemented_features_have_a_distinct_category() {
    unsupported("fn recurse() { recurse(); }");
    assert!(compile("type XY = { x: i32, y: i32 };").is_ok());
    assert!(compile("class R {} fn f(r: &R) {}").is_ok());
    assert!(compile("class R {} fn f(r: &mut R) {}").is_ok());
    unsupported("class R {} extern fn f(r: &R);");
    assert!(compile("fn f<T>() {}").is_ok());
    assert!(compile("type Cell<T> = { value: T };").is_ok());
    unsupported("class Cell<T> {}");
    assert!(compile("fn main() { while true {} }").is_ok());
    assert!(compile("fn number(x: u32) {}").is_ok());
    assert!(compile("fn main() { let flag = true; }").is_ok());
}

#[test]
fn consuming_input_then_issuing_a_new_resource_is_not_identity_forwarding() {
    let text = format!(
        "{PRELUDE}
        fn replace(old: Ticket ~Live) -> Option<Ticket +Live> {{ release(old); return acquire(); }}
        fn main() -> Option<Ticket +Live> {{
            match acquire() {{
                Some(old) => {{ return replace(old); }},
                None => {{ return None; }},
            }};
        }}"
    );
    let result = execute(&text, &[true, true]);
    assert_eq!(result.consumed, [0]);
    assert_eq!(result.value, Value::Some(Box::new(Value::Resource(1))));
    assert_eq!(result.issued.len(), 2);
}

#[test]
fn early_return_does_not_leave_the_other_arm_unchecked() {
    let text = source("match acquire() { Some(t) => { release(t); return; }, None => {}, };");
    for choice in [false, true] {
        assert_eq!(
            execute(&text, &[choice]).consumed.len(),
            usize::from(choice)
        );
    }
}

#[test]
fn mutual_recursion_and_source_nesting_have_bounded_diagnostics() {
    unsupported("fn a() { b(); } fn b() { a(); }");
    let ty = format!("{}void{}", "Option<".repeat(140), ">".repeat(140));
    unsupported(&format!("fn main() -> {ty} {{ return None; }}"));
}

#[test]
fn unit_values_can_be_copied() {
    let program = compile("fn main() { let a = Some(()); let b = a; a; b; }").unwrap();
    assert_eq!(
        program.run("main", Config::default()).unwrap().value,
        Value::Unit
    );
}

#[test]
fn nested_scopes_restore_shadowed_names() {
    let text = source(
        "let pending = acquire(); { let pending = (); pending; }
        match pending { Some(t) => { release(t); }, None => {}, };",
    );
    assert_eq!(execute(&text, &[true]).consumed, [0]);
}

#[test]
fn all_two_acquisition_traces_preserve_the_ledger() {
    let text = format!(
        "{PRELUDE}
        fn one() {{ match acquire() {{ Some(t) => {{ release(t); }}, None => {{}}, }}; }}
        fn main() {{ one(); one(); }}"
    );
    let program = compile(&text).unwrap();
    for a in [false, true] {
        for b in [false, true] {
            let result = program.run("main", config(&[a, b])).unwrap();
            let count = usize::from(a) + usize::from(b);
            assert_eq!(result.issued.len(), count);
            assert_eq!(result.consumed, (0..count).collect::<Vec<_>>());
            assert_eq!(result.choices_used, 2);
        }
    }
}

#[test]
fn binding_names_are_not_hardcoded() {
    let text = include_str!("../examples/p1_cleanup.cappu")
        .replace_source("acquire", "request_lease")
        .replace_source("release", "return_lease")
        .replace_source("Ticket", "Lease")
        .replace_source("Live", "Outstanding");
    let mut cfg = Config {
        choices: vec![true],
        ..Config::default()
    };
    cfg.bindings.insert("request_lease".into(), HostOp::Issue);
    cfg.bindings.insert("return_lease".into(), HostOp::Consume);
    let result = compile(&text).unwrap().run("main", cfg).unwrap();
    assert_eq!(result.issued[0].ty, "Lease");
    assert!(result.issued[0].capabilities.contains("Outstanding"));
    assert_eq!(result.consumed, [0]);
}

#[test]
fn runtime_requires_explicit_well_typed_bindings_and_choices() {
    let program = compile(include_str!("../examples/p1_cleanup.cappu")).unwrap();
    assert_eq!(
        program.run("main", Config::default()).unwrap_err().code,
        "E4001"
    );
    let mut wrong = config(&[true]);
    wrong.bindings.insert("release".into(), HostOp::Unit);
    assert_eq!(program.run("main", wrong).unwrap_err().code, "E4001");
    assert_eq!(program.run("main", config(&[])).unwrap_err().code, "E4002");
    let mut limited = config(&[true]);
    limited.fuel = 0;
    assert_eq!(program.run("main", limited).unwrap_err().code, "E4004");
}

#[test]
fn ir_exposes_resolved_calls_and_move_operations() {
    let ir = compile(include_str!("../examples/p1_cleanup.cappu"))
        .unwrap()
        .emit_ir()
        .unwrap();
    assert!(ir.contains("move %"));
    assert!(ir.contains("call @"));
    assert!(ir.contains("consume"));
    assert!(!ir.contains("unreachable-read"));
}

#[test]
fn comments_and_source_locations_are_preserved() {
    let text = "/* outer /* nested */ comment */\nfn main() {\n    missing();\n}";
    let error = compile(text).unwrap_err();
    assert_eq!(
        (error.code, error.span.line, error.span.column),
        ("E1002", 3, 5)
    );
    rejects("/* missing end", "E0001");
}

#[test]
fn local_values_shadow_functions_in_the_value_namespace() {
    rejects("fn f() {} fn main() { let f = (); f(); }", "E2001");
}

#[test]
fn grouping_preserves_moves_and_comment_columns_count_characters() {
    let text = source(
        "let _pending = (acquire()); match (_pending) {
        Some(_ticket) => { release((_ticket)); }, None => {},
    };",
    );
    assert_eq!(execute(&text, &[true]).consumed, [0]);
    let error = compile("fn main() { /*中文*/ missing(); }").unwrap_err();
    assert_eq!(error.span.column, 20);
    unsupported("fn main() { let pair = ((), ()); }");
}

#[test]
fn cli_checks_runs_and_reports_invalid_vs_unsupported() {
    let exe = env!("CARGO_BIN_EXE_cappu");
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/p1_cleanup.cappu");
    let output = Command::new(exe)
        .arg("run")
        .arg(&path)
        .args([
            "--bind",
            "acquire=issue",
            "--bind",
            "release=consume",
            "--choices",
            "1",
        ])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(String::from_utf8_lossy(&output.stdout).contains("\"consumed\":[0]"));
    let bad = path.with_file_name("p1_leak.cappu");
    let output = Command::new(exe).arg("check").arg(bad).output().unwrap();
    assert_eq!(output.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&output.stderr).contains("E3002"));
    let output = Command::new(exe)
        .arg("check")
        .arg(&path)
        .arg("--typo")
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
}

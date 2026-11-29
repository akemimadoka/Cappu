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

const PRELUDE: &str = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(ticket: Ticket ~Live);";

fn parity(source: &str) -> cappu_bootstrap::runtime::Outcome {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../build/owned calls")
        .join(format!(
            "{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
    fs::create_dir_all(&dir).unwrap();
    let output = fs::canonicalize(dir)
        .unwrap()
        .join(format!("native{}", std::env::consts::EXE_SUFFIX));
    let bindings = BTreeMap::from([
        ("issue".into(), HostOp::Issue),
        ("release".into(), HostOp::Consume),
    ]);
    let program = compile(source).unwrap();
    let result = program
        .run(
            "main",
            Config {
                bindings: bindings.clone(),
                ..Config::default()
            },
        )
        .unwrap();
    program
        .build_native(
            "owned.cappu",
            &output,
            &BuildConfig {
                bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    let native = Command::new(output).output().unwrap();
    assert!(
        native.status.success(),
        "{}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(
        String::from_utf8(native.stdout).unwrap().trim(),
        result.to_json()
    );
    result
}

#[test]
fn consuming_and_forwarding_inputs_keep_distinct_original_identities() {
    let outcome = parity(include_str!("../examples/owned_forwarding.cappu"));
    assert_eq!(outcome.value, Value::Resource(1));
    assert_eq!(outcome.consumed, [0]);
}

#[test]
fn preserving_calls_compose_through_aliases_and_nested_options() {
    let source = format!("{PRELUDE}
fn relay(ticket: Ticket +Live) -> Ticket +Live {{ let moved = ticket; return moved; }}
fn wrap(ticket: Ticket +Live) -> Option<Option<Ticket +Live>> {{ return Some(Some(relay(ticket))); }}
fn main() -> Ticket +Live {{
    let nested = wrap(issue());
    match nested {{ Some(inner) => {{ match inner {{ Some(ticket) => {{ return ticket; }} }} }} }}
}}");
    let result = parity(&source);
    assert_eq!(result.value, Value::Resource(0));
    assert!(result.consumed.is_empty());
}

#[test]
fn a_consuming_input_may_be_forwarded_internally_then_consumed() {
    let source = format!(
        "{PRELUDE}
fn relay(ticket: Ticket +Live) -> Ticket +Live {{ return ticket; }}
fn finish(ticket: Ticket ~Live) {{ release(relay(ticket)); }}
fn main() {{ finish(issue()); }}"
    );
    assert_eq!(parity(&source).consumed, [0]);
}

#[test]
fn consuming_the_old_identity_and_issuing_a_new_one_is_explicit() {
    let source = format!(
        "{PRELUDE}
fn replace(original: Ticket ~Live) -> Ticket +Live {{ release(original); return issue(); }}
fn main() -> Ticket +Live {{ return replace(issue()); }}"
    );
    let outcome = parity(&source);
    assert_eq!(outcome.consumed, [0]);
    assert_eq!(outcome.value, Value::Resource(1));
    let invalid = source.replace("original: Ticket ~Live", "original: Ticket +Live");
    assert_eq!(compile(&invalid).unwrap_err().code, "E3004");
    assert_eq!(
        compile(include_str!("m1/replace_preserved_input.cappu"))
            .unwrap_err()
            .code,
        "E3004"
    );
}

#[test]
fn preserving_contract_cannot_return_none_after_consuming_the_input() {
    let source = format!(
        "{PRELUDE}
fn wrong(ticket: Ticket +Live, flag: bool) -> Option<Ticket +Live> {{
    if flag {{ return Some(ticket); }} else {{ release(ticket); return None; }}
}}
fn main() {{}}"
    );
    assert_eq!(compile(&source).unwrap_err().code, "E3004");
}

#[test]
fn signatures_do_not_expose_private_none_facts_without_a_preserving_input() {
    let source = format!(
        "{PRELUDE}
fn private() -> Option<Ticket +Live> {{ return None; }}
fn main() {{ let pending = private(); }}"
    );
    assert_eq!(compile(&source).unwrap_err().code, "E3002");
}

#[test]
fn multiple_capabilities_are_forwarded_together_without_erasure() {
    let source = "linear concept Live {} linear concept Mapped {} class Ticket {}
extern fn issue() -> Ticket +Live +Mapped; extern fn release(t: Ticket ~Live ~Mapped);
fn relay(t: Ticket +Live +Mapped) -> Ticket +Live +Mapped { return t; }
fn main() { release(relay(issue())); }";
    assert_eq!(parity(source).consumed, [0]);
}

#[test]
fn broader_routes_stay_explicitly_unsupported_by_the_initial_profile() {
    let ambiguous = format!(
        "{PRELUDE}
fn choose(a: Ticket +Live, b: Ticket +Live) -> Ticket +Live {{ return a; }}"
    );
    assert_eq!(
        compile(&ambiguous).unwrap_err().category,
        Category::Unsupported
    );
    let program = include_str!("../examples/owned_forwarding.cappu");
    assert!(compile(program).is_ok());
    let bindings = BTreeMap::from([
        ("issue".into(), HostOp::Issue),
        ("release".into(), HostOp::Consume),
    ]);
    assert_eq!(
        emit_coq(program, &bindings).unwrap_err().category,
        Category::Unsupported
    );
}

#[test]
fn optional_input_forwarding_handles_both_presence_paths() {
    for expression in ["None", "Some(issue())"] {
        let source = format!(
            "{PRELUDE}
fn relay_optional(pending: Option<Ticket +Live>) -> Option<Ticket +Live> {{ return pending; }}
fn main() -> Option<Ticket +Live> {{ return relay_optional({expression}); }}"
        );
        let result = parity(&source);
        assert_eq!(result.issued.len(), usize::from(expression != "None"));
        assert!(result.consumed.is_empty());
    }
}

#[test]
fn optional_input_can_be_refilled_only_on_the_absent_path() {
    for expression in ["None", "Some(issue())"] {
        let source = format!(
            "{PRELUDE}
fn fill(pending: Option<Ticket +Live>) -> Ticket +Live {{
    match pending {{ Some(ticket) => {{ return ticket; }}, None => {{ return issue(); }}, }}
}}
fn main() -> Ticket +Live {{ return fill({expression}); }}"
        );
        let result = parity(&source);
        assert_eq!(result.issued.len(), 1);
        assert_eq!(result.value, Value::Resource(0));
    }
}

#[test]
fn a_known_present_optional_input_proves_the_preserved_return_is_present() {
    let source = format!(
        "{PRELUDE}
fn relay_optional(pending: Option<Ticket +Live>) -> Option<Ticket +Live> {{ return pending; }}
fn main() -> Ticket +Live {{
    let pending = relay_optional(Some(issue()));
    match pending {{ Some(ticket) => {{ return ticket; }} }}
}}"
    );
    assert_eq!(parity(&source).value, Value::Resource(0));
    let unknown = source.replace("Some(issue())", "None");
    assert_eq!(compile(&unknown).unwrap_err().code, "E2004");
}

#[test]
fn nested_optional_inputs_do_not_invent_an_inner_resource() {
    let prelude = format!(
        "{PRELUDE}
fn flatten(pending: Option<Option<Ticket +Live>>) -> Option<Ticket +Live> {{
    match pending {{ Some(inner) => {{ return inner; }}, None => {{ return None; }}, }}
}}"
    );
    for expression in ["None", "Some(None)", "Some(Some(issue()))"] {
        let source = format!(
            "{prelude} fn main() -> Option<Ticket +Live> {{ return flatten({expression}); }}"
        );
        let result = parity(&source);
        assert_eq!(
            result.issued.len(),
            usize::from(expression == "Some(Some(issue()))")
        );
    }
    let bad = format!(
        "{prelude} fn main() {{
        let pending = flatten(Some(None));
        match pending {{ None => {{}} }}
    }}"
    );
    assert_eq!(
        compile(&bad).unwrap_err().code,
        "E2004",
        "absence is not a private body fact"
    );
}

#[test]
fn replacing_an_optional_present_input_is_not_identity_preservation() {
    let source = format!(
        "{PRELUDE}
fn wrong(pending: Option<Ticket +Live>) -> Option<Ticket +Live> {{
    match pending {{
        Some(ticket) => {{ release(ticket); return Some(issue()); }},
        None => {{ return None; }},
    }}
}}
fn main() {{}}"
    );
    assert_eq!(compile(&source).unwrap_err().code, "E3004");
}

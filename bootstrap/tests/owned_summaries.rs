#[path = "common/mutation.rs"]
mod mutation;
use mutation::SourceMutation;

mod common;

use cappu_bootstrap::{
    compile, emit_coq,
    native::BuildConfig,
    runtime::{Config, HostOp, RuntimeEvent},
    Category,
};
use std::{collections::BTreeMap, fs, path::PathBuf, process::Command};

const LINEAR_ALLOCATION: &str = include_str!("../examples/linear_try_own.cappu");

#[test]
fn allocation_cases_forward_the_same_ticket_and_both_capabilities() {
    assert_allocation_returns_original(LINEAR_ALLOCATION);
}

#[test]
fn standard_result_allocation_forwards_the_same_two_capability_ticket() {
    // The test host is currently available only at the single-file entry point.
    let library = include_str!("../../stdlib/result.cappu").replace_source("\npub ", "\n");
    let source = format!(
        "{library}\n{}",
        r"
        linear concept Mapping {}
        linear concept Slot {}
        class Ticket {}
        extern fn issue() -> Ticket +Mapping +Slot;
        extern fn release(value: Ticket ~Mapping ~Slot);
        fn main() -> u32 {
            match try_own(issue()) {
                Ok(owner) => { release(owned_into_inner(owner)); },
                Err(original) => { release(original); },
            };
            return 42;
        }
    ",
    );
    assert_allocation_returns_original(&source);
}

fn assert_allocation_returns_original(source: &str) {
    let cfg = config();
    let (program, output) = artifact(source, &cfg);
    let layout = (size_of::<usize>(), align_of::<usize>());
    for (budget, events) in [
        (
            0,
            vec![RuntimeEvent::HeapFailed {
                size: layout.0,
                align: layout.1,
            }],
        ),
        (
            1,
            vec![
                RuntimeEvent::HeapAllocated {
                    size: layout.0,
                    align: layout.1,
                },
                RuntimeEvent::HeapReleased,
            ],
        ),
    ] {
        let mut vm_events = Vec::new();
        let outcome = program
            .run_with_events(
                "main",
                cfg.clone(),
                cappu_bootstrap::runtime::HeapOptions {
                    budget: Some(budget),
                    trace: true,
                },
                &mut vm_events,
            )
            .unwrap();
        assert_eq!(vm_events, events);
        assert_eq!(outcome.issued.len(), 1);
        assert_eq!(outcome.consumed, [0]);
        assert_eq!(
            outcome.capabilities_consumed,
            [(0, "Mapping".into()), (0, "Slot".into())]
        );
        let native = Command::new(&output)
            .env("PATH", "")
            .args(["--heap-budget", &budget.to_string(), "--trace-heap", "yes"])
            .output()
            .unwrap();
        assert!(native.status.success(), "{native:?}");
        assert_eq!(
            String::from_utf8_lossy(&native.stdout).trim(),
            outcome.to_json()
        );
        let expected: Vec<_> = events.iter().map(ToString::to_string).collect();
        assert_eq!(
            String::from_utf8_lossy(&native.stderr)
                .lines()
                .collect::<Vec<_>>(),
            expected
        );
    }
}

#[test]
fn a_specialized_aggregate_keeps_separate_original_leaves_through_case_routes() {
    let head = LINEAR_ALLOCATION.split("fn main()").next().unwrap();
    let head = head.replace_source(
        "    match result {",
        "    if result.tag == 0 { let _ = result.tag; }\n    match result {",
    );
    let source = format!(
        "{head}\n{}",
        "
        type Pair = { left:Ticket +Mapping +Slot, right:Ticket +Mapping +Slot };
        fn main()->u32 {
            let returned = roundtrip(Pair{left:issue(),right:issue()});
            release(returned.right);
            release(returned.left);
            return 42;
        }
    "
    );
    assert_eq!(parity(&source).consumed, [1, 0]);
}

#[test]
fn tagged_routes_reject_missing_duplicate_and_replacement_identities() {
    for (source, code) in [
        (
            LINEAR_ALLOCATION.replace_source("        return.payload.err <- value;\n", ""),
            "E3004",
        ),
        (
            LINEAR_ALLOCATION.replace_source(
                "        return.payload.err <- value;",
                "        return.payload.ok.payload <- value;",
            ),
            "E2009",
        ),
        (
            LINEAR_ALLOCATION.replace_source(
                "        return <- result.payload.err;",
                "        return <- result.payload.ok.payload;",
            ),
            "E2009",
        ),
    ] {
        assert_eq!(compile(&source).unwrap_err().code, code, "{source}");
    }
    let source = format!(
        "{LINEAR_ALLOCATION}
       fn fake(value:Ticket +Mapping +Slot, other:Ticket +Mapping +Slot)
           -> Allocation<Ticket +Mapping +Slot>
           ensures ownership {{ return.payload.err <- value; consume other ~Mapping ~Slot; }}
       {{ release(value); return Allocation::<Ticket +Mapping +Slot>
           {{tag:1,payload:OwnedOutcome::<Ticket +Mapping +Slot>{{err:other}}}}; }}
    "
    );
    assert_eq!(compile(&source).unwrap_err().code, "E3004");
    let source = format!(
        "{LINEAR_ALLOCATION}
       fn incomplete<T>(value:T)->Allocation<T>
           ensures ownership {{ return.payload.err <- value; }}
       {{ return try_own(value); }}
    "
    );
    assert_eq!(compile(&source).unwrap_err().code, "E3004");
    let source = format!(
        "{LINEAR_ALLOCATION}
        type Pair = {{ left:Ticket +Mapping +Slot, right:Ticket +Mapping +Slot }};
        type Payload = union {{ pair:Pair, single:Ticket +Mapping +Slot }};
        class Wrapped {{
            priv tag:u8, priv payload:Payload,
            invariant((self.tag==0 && active(self.payload.pair))
                || (self.tag==1 && active(self.payload.single)))
        }}
        fn duplicate(value:Ticket +Mapping +Slot) -> Wrapped
            ensures ownership {{
                return.payload.pair.left <- value;
                return.payload.pair.right <- value;
            }}
        {{ return Wrapped{{tag:1,payload:Payload{{single:value}}}}; }}
    "
    );
    assert_eq!(compile(&source).unwrap_err().code, "E2009");
}

#[test]
fn a_maybe_absent_case_does_not_promise_an_unconditional_origin() {
    let source = format!(
        "{LINEAR_ALLOCATION}
        type OptionalTicket = union {{ held:Ticket +Mapping +Slot, empty:void }};
        class Wrapped {{
            priv tag:u8, priv payload:OptionalTicket,
            invariant((self.tag==0 && active(self.payload.held))
                || (self.tag==1 && active(self.payload.empty)))
        }}
        fn get_or_issue(value:Wrapped)->Ticket +Mapping +Slot
            ensures ownership {{ return <- value.payload.held; }}
        {{
            if value.tag==0 {{return value.payload.held;}}
            return issue();
        }}
        fn no_case_hint(value:Wrapped)->Ticket +Mapping +Slot
            ensures ownership {{ return <- value.payload.held; }}
        {{ return get_or_issue(value); }}
    "
    );
    let error = compile(&source).unwrap_err();
    assert_eq!(error.code, "E0002", "{error:?}");
    assert!(
        error.message.contains("every possible input case"),
        "{error:?}"
    );
}

#[test]
fn a_tagged_match_cannot_discard_a_linear_payload() {
    for pattern in ["Ok(_)", "_"] {
        let source = format!("{LINEAR_ALLOCATION}
            fn bad(value:Allocation<Ticket +Mapping +Slot>)->Ticket +Mapping +Slot
                ensures ownership {{ return <- value.payload.ok.payload; return <- value.payload.err; }}
            {{
                match value {{
                    {pattern} => {{ return issue(); }},
                    Err(original) => {{ return original; }},
                }};
            }}
        ");
        let error = compile(&source).unwrap_err();
        assert_eq!(error.code, "E3002", "{error:?}");
    }
}

const PRELUDE: &str = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live; extern fn release(ticket: Ticket ~Live);";
const PAIR: &str = "type Pair = { left: Ticket +Live, right: Ticket +Live };";

fn directory() -> PathBuf {
    common::directory("owned summaries")
}
fn config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}
fn artifact(source: &str, config: &Config) -> (cappu_bootstrap::CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let output = directory().join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "summaries.cappu",
            &output,
            &BuildConfig {
                bindings: config.bindings.clone(),
                ..BuildConfig::default()
            },
        )
        .unwrap();
    (program, output)
}
fn parity(source: &str) -> cappu_bootstrap::runtime::Outcome {
    let cfg = config();
    let (program, output) = artifact(source, &cfg);
    let expected = program.run("main", cfg).unwrap();
    let actual = Command::new(output).output().unwrap();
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
fn rejects(body: &str, code: &str) {
    let error = compile(&format!("{PRELUDE}\n{body}")).unwrap_err();
    assert_eq!(error.category, Category::InvalidProgram, "{error:?}");
    assert_eq!(error.code, code, "{error:?}");
}

#[test]
fn aggregate_calls_compose_consumption_and_exact_original_identity_routes() {
    let result = parity(include_str!("../examples/owned_aggregates.cappu"));
    assert_eq!(result.consumed, [0, 2]);
    assert_eq!(result.issued.len(), 4);
    assert!(result
        .to_json()
        .contains("\"value\":{\"left\":{\"resource\":1},\"right\":{\"resource\":3}}"));
}

#[test]
fn explicit_host_consumption_uses_the_normalized_public_contract() {
    let source = "linear concept Live {} class Ticket {}
extern fn issue() -> Ticket +Live;
extern fn release(t: Ticket +Live) ensures ownership { consume t ~Live; };
fn main() { release(issue()); }";
    assert_eq!(parity(source).consumed, [0]);
}

#[test]
fn same_type_inputs_cannot_swap_routes_or_replace_an_original() {
    let prefix = format!(
        "{PAIR}
fn combine(a: Ticket +Live, b: Ticket +Live) -> Pair
 ensures ownership {{ return.left <- a; return.right <- b; }}"
    );
    rejects(
        &format!("{prefix} {{ return Pair {{ left: b, right: a }}; }}"),
        "E3004",
    );
    rejects(
        &format!("{prefix} {{ release(a); return Pair {{ left: issue(), right: b }}; }}"),
        "E3004",
    );
    rejects(
        &format!("{prefix} {{ release(b); return Pair {{ left: a, right: issue() }}; }}"),
        "E3004",
    );
    rejects(&format!("{PAIR} fn combine(a: Ticket +Live, b: Ticket +Live) -> Pair {{ return Pair {{ left: a, right: b }}; }}"), "E2009");
}

#[test]
fn nested_optional_aggregate_cleanup_joins_absence_and_consumption() {
    let source = format!("{PRELUDE} {PAIR}
fn clean(value: Option<Option<Pair>>) ensures ownership {{
 consume value.Some.Some.left ~Live; consume value.Some.Some.right ~Live;
}} {{
 match value {{ Some(inner) => {{ match inner {{ Some(pair) => {{ release(pair.right); release(pair.left); }}, None => {{}}, }}; }}, None => {{}}, }};
}}
fn main() {{ clean(None); clean(Some(None)); clean(Some(Some(Pair {{ left: issue(), right: issue() }}))); }}");
    assert_eq!(parity(&source).consumed, [1, 0]);
    rejects(
        &source
            .strip_prefix(PRELUDE)
            .unwrap()
            .replace_source("release(pair.left);", "pair.left;"),
        "E3002",
    );
}

#[test]
fn consumption_of_one_field_does_not_discharge_another_fields_obligation() {
    rejects(
        &format!(
            "{PAIR}
fn wrong(pair: Pair) ensures ownership {{ consume pair.left ~Live; consume pair.right ~Live; }}
{{ release(pair.left); pair.right; }}"
        ),
        "E3002",
    );
    rejects(&format!("{PAIR}
fn wrong(pair: Pair) -> Ticket +Live ensures ownership {{ consume pair.left ~Live; return <- pair.right; }}
{{ return pair.left; }}"), "E3002");
}

#[test]
fn conflicting_unknown_and_aliased_paths_are_signature_errors() {
    for summary in [
        "return.left <- pair.left; return.right <- pair.left;",
        "return.left <- pair.left; return.left <- pair.right;",
        "return.left <- pair.missing; return.right <- pair.right;",
        "return.left <- missing.left; return.right <- pair.right;",
        "consume pair.left ~Other; return.right <- pair.right;",
        "consume pair.left ~Live; consume pair.left ~Live; return.right <- pair.right;",
        "return.left <- pair.left;",
    ] {
        rejects(&format!("{PAIR} fn bad(pair: Pair) -> Pair ensures ownership {{ {summary} }} {{ return pair; }}"), "E2009");
    }
    rejects("type Base = { item: Ticket +Live }; type Outer = { ..Base };
fn bad(value: Outer) ensures ownership { consume value.item ~Live; consume value.Base.item ~Live; } {}", "E2009");
    rejects("type Data = { count: usize }; fn bad(value: Data) ensures ownership { consume value.count ~Live; } {}", "E2009");
}

#[test]
fn embedded_paths_and_multiple_capabilities_keep_one_original_identity() {
    let source = "linear concept Live {} linear concept Reserved {} class Ticket {}
extern fn issue() -> Ticket +Live +Reserved; extern fn release(t: Ticket ~Live ~Reserved);
type Base = { item: Ticket +Live +Reserved }; type Outer = { ..Base };
fn take(value: Outer) -> Ticket +Live +Reserved ensures ownership { return <- value.item; }
{ return value.Base.item; }
fn main() { release(take(Outer { Base: Base { item: issue() } })); }";
    assert_eq!(parity(source).consumed, [0]);
    rejects(
        "type Box = { item: Ticket +Live };
fn wrong(value: Box) -> Ticket ensures ownership { return <- value.item; } {}",
        "E2009",
    );
}

#[test]
fn independent_optional_routes_run_every_presence_combination() {
    let source = "linear concept Live {} class Ticket {}
extern fn acquire() -> Option<Ticket +Live>; extern fn release(t: Ticket ~Live);
type Pair = { left: Option<Ticket +Live>, right: Option<Ticket +Live> };
fn combine(a: Option<Ticket +Live>, b: Option<Ticket +Live>) -> Pair
ensures ownership { return.left.Some <- a.Some; return.right.Some <- b.Some; }
{ return Pair { left: a, right: b }; }
fn clean(p: Option<Ticket +Live>) ensures ownership { consume p.Some ~Live; }
{ match p { Some(t) => { release(t); }, None => {}, }; }
fn main() -> Option<Ticket +Live> { let pair = combine(acquire(), acquire()); clean(pair.left); return pair.right; }";
    let cfg = Config {
        bindings: BTreeMap::from([
            ("acquire".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let (program, output) = artifact(source, &cfg);
    for bits in ["00", "01", "10", "11"] {
        let expected = program
            .run(
                "main",
                Config {
                    choices: bits.chars().map(|c| c == '1').collect(),
                    ..cfg.clone()
                },
            )
            .unwrap();
        let actual = Command::new(&output)
            .args(["--choices", bits])
            .output()
            .unwrap();
        assert!(
            actual.status.success(),
            "{}",
            String::from_utf8_lossy(&actual.stderr)
        );
        assert_eq!(
            String::from_utf8(actual.stdout).unwrap().trim(),
            expected.to_json()
        );
        assert_eq!(
            expected.issued.len(),
            bits.bytes().filter(|c| *c == b'1').count()
        );
        assert_eq!(expected.consumed.len(), usize::from(bits.starts_with('1')));
    }
}

#[test]
fn absent_inputs_do_not_force_absent_outputs_or_reveal_private_tags() {
    let source = format!("{PRELUDE}
type Box = {{ pending: Option<Ticket +Live> }};
fn refill(value: Box) -> Box ensures ownership {{ return.pending.Some <- value.pending.Some; }}
{{ match value.pending {{ Some(t) => {{ return Box {{ pending: Some(t) }}; }}, None => {{ return Box {{ pending: Some(issue()) }}; }}, }}; }}
fn main() {{ let output = refill(Box {{ pending: None }});
 match output.pending {{ Some(t) => {{ release(t); }}, None => {{}}, }}; }}");
    assert_eq!(parity(&source).consumed, [0]);
    rejects(
        &source
            .strip_prefix(PRELUDE)
            .unwrap()
            .replace_source("Some(t) => { release(t); }, None => {},", "None => {},"),
        "E2004",
    );
    let present = source
        .replace_source(
            "refill(Box { pending: None })",
            "refill(Box { pending: Some(issue()) })",
        )
        .replace_source(
            "Some(t) => { release(t); }, None => {},",
            "Some(t) => { release(t); },",
        );
    assert_eq!(parity(&present).consumed, [0]);
}

#[test]
fn incompatible_or_disappearing_return_paths_are_rejected() {
    rejects(
        "fn wrong(t: Ticket +Live) -> Option<Ticket +Live>
ensures ownership { return.Some <- t; } { release(t); return None; }",
        "E3004",
    );
    rejects(
        "linear concept Extra {} fn wrong(t: Ticket +Live) -> Ticket +Live +Extra
ensures ownership { return <- t; } {}",
        "E2009",
    );
    rejects(
        "fn wrong(t: Ticket ~Live) -> Ticket +Live ensures ownership { return <- t; } {}",
        "E2009",
    );
}

#[test]
fn explicit_summaries_and_partial_transitions_are_coq_scope_boundaries() {
    let source = include_str!("../examples/owned_aggregates.cappu");
    assert_eq!(
        emit_coq(source, &config().bindings).unwrap_err().category,
        Category::Unsupported
    );
    let partial = "linear concept A {} linear concept B {} class Ticket {}
extern fn step(t: Ticket ~A +B) -> Ticket +B ensures ownership { return <- t; };";
    compile(partial).unwrap();
    assert_eq!(
        emit_coq(partial, &BTreeMap::from([("step".into(), HostOp::Consume)]))
            .unwrap_err()
            .category,
        Category::Unsupported
    );
}

#[test]
fn finite_summary_limit_rejects_shared_linear_graphs_before_expansion() {
    let mut source = format!("{PRELUDE} type T0 = {{ item: Ticket +Live }};\n");
    for index in 1..55 {
        source.push_str(&format!(
            "type T{index} = {{ left: T{}, right: T{} }};\n",
            index - 1,
            index - 1
        ));
    }
    source.push_str("fn relay(value: T54) -> T54 { return value; }");
    let error = compile(&source).unwrap_err();
    assert_eq!(error.category, Category::Unsupported);
    assert!(error.message.contains("256"));
}

#[test]
fn native_contract_guards_detect_wrong_positions_even_when_total_ownership_balances() {
    let source = format!("{PRELUDE} {PAIR}
fn pair(a: Ticket +Live, b: Ticket +Live) -> Pair ensures ownership {{ return.left <- a; return.right <- b; }}
{{ return Pair {{ left: a, right: b }}; }}
fn main() -> Pair {{ return pair(issue(), issue()); }}");
    let program = compile(&source).unwrap();
    let c = program
        .emit_c11("main", &config().bindings, "corrupted.cappu")
        .unwrap();
    // Corrupt only the returned payload after normal checked lowering. Equal
    // resource counts must not hide the swapped identity-to-position relation.
    let swapped = c.replace_source(".f0 = v0, .f1 = v1", ".f0 = v1, .f1 = v0");
    assert_ne!(c, swapped, "locate the emitted checked constructor");
    let dir = directory();
    let input = dir.join("corrupted.c");
    let output = dir.join(format!("corrupted{}", std::env::consts::EXE_SUFFIX));
    fs::write(&input, swapped).unwrap();
    let compiler =
        std::env::var_os("CC").unwrap_or_else(|| if cfg!(windows) { "gcc" } else { "cc" }.into());
    let built = Command::new(compiler)
        .args(["-std=c11", "-O2"])
        .current_dir(&dir)
        .arg("corrupted.c")
        .arg("-o")
        .arg(output.file_name().unwrap())
        .output()
        .unwrap();
    assert!(
        built.status.success(),
        "{}",
        String::from_utf8_lossy(&built.stderr)
    );
    let result = Command::new(output).output().unwrap();
    assert_eq!(result.status.code(), Some(3));
    assert!(String::from_utf8_lossy(&result.stderr).contains("E4003"));
}
